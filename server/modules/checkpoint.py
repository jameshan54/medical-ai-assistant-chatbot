"""Single-turn checkpointed agent state and failure recovery.

Does **not** add multi-turn conversation architecture. Checkpoints track stages
within one request so a mid-flight failure can resume from tool evidence
already gathered, without re-calling tools.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class AgentStage(str, Enum):
    CREATED = "created"
    INPUT_CLASSIFIED = "input_classified"
    INVOKING = "invoking"
    TOOLS_DONE = "tools_done"
    RESPONSE_DRAFTED = "response_drafted"
    VALIDATED = "validated"
    COMPLETE = "complete"
    FAILED = "failed"
    RECOVERED = "recovered"


@dataclass
class AgentCheckpoint:
    """In-memory (optionally disk-backed) state for one single-turn request."""

    request_id: str
    stage: AgentStage = AgentStage.CREATED
    tools_used: list[str] = field(default_factory=list)
    # Tool evidence kept for recovery; not written to logs by default.
    sql_text: str | None = None
    sql_result: dict[str, Any] | None = None
    rag_text: str | None = None
    sources: list[str] = field(default_factory=list)
    draft_response: str | None = None
    error_kind: str | None = None
    error_message: str | None = None
    retry_count: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # Persist path when disk checkpointing is enabled
    path: str | None = None

    def touch(self, stage: AgentStage | None = None) -> None:
        if stage is not None:
            self.stage = stage
        self.updated_at = time.time()

    def record_tools(
        self,
        *,
        tools_used: list[str] | None = None,
        sql_text: str | None = None,
        sql_result: dict[str, Any] | None = None,
        rag_text: str | None = None,
        sources: list[str] | None = None,
    ) -> None:
        if tools_used is not None:
            self.tools_used = list(tools_used)
        if sql_text is not None:
            self.sql_text = sql_text
        if sql_result is not None:
            self.sql_result = sql_result
        if rag_text is not None:
            self.rag_text = rag_text
        if sources is not None:
            self.sources = list(sources)
        if self.sql_text or self.rag_text or self.tools_used:
            self.touch(AgentStage.TOOLS_DONE)

    def to_public_dict(self) -> dict[str, Any]:
        """Metadata safe for logs/traces — no personal HRV numbers."""
        return {
            "request_id": self.request_id,
            "stage": self.stage.value,
            "tools_used": list(self.tools_used),
            "has_sql_evidence": bool(self.sql_text),
            "has_rag_evidence": bool(self.rag_text),
            "source_count": len(self.sources),
            "retry_count": self.retry_count,
            "error_kind": self.error_kind,
            # error_message redacted to type-level info only
            "error_type": (self.error_message or "")[:80] if self.error_message else None,
        }


def new_checkpoint(*, request_id: str | None = None) -> AgentCheckpoint:
    return AgentCheckpoint(request_id=request_id or uuid.uuid4().hex[:12])


def checkpoint_dir() -> Path:
    raw = (os.getenv("HRV_CHECKPOINT_DIR") or "").strip()
    if raw:
        path = Path(raw)
    else:
        path = Path(tempfile.gettempdir()) / "hrv_agent_checkpoints"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_checkpoint(cp: AgentCheckpoint, *, persist: bool = False) -> AgentCheckpoint:
    """Optionally persist checkpoint JSON for failure-recovery tests.

    Sensitive fields (sql_result numbers) are stored only when persist=True and
    HRV_CHECKPOINT_PERSIST=1 — default is in-memory only.
    """
    cp.touch()
    allow = persist or os.getenv("HRV_CHECKPOINT_PERSIST", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if not allow:
        return cp

    payload = asdict(cp)
    # Convert enum
    payload["stage"] = cp.stage.value
    path = checkpoint_dir() / f"{cp.request_id}.json"
    path.write_text(json.dumps(payload, default=str), encoding="utf-8")
    cp.path = str(path)
    return cp


def load_checkpoint(request_id: str) -> AgentCheckpoint | None:
    path = checkpoint_dir() / f"{request_id}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    stage = AgentStage(data.get("stage", AgentStage.CREATED.value))
    return AgentCheckpoint(
        request_id=data["request_id"],
        stage=stage,
        tools_used=list(data.get("tools_used") or []),
        sql_text=data.get("sql_text"),
        sql_result=data.get("sql_result"),
        rag_text=data.get("rag_text"),
        sources=list(data.get("sources") or []),
        draft_response=data.get("draft_response"),
        error_kind=data.get("error_kind"),
        error_message=data.get("error_message"),
        retry_count=int(data.get("retry_count") or 0),
        created_at=float(data.get("created_at") or time.time()),
        updated_at=float(data.get("updated_at") or time.time()),
        path=str(path),
    )


def delete_checkpoint(request_id: str) -> None:
    path = checkpoint_dir() / f"{request_id}.json"
    if path.is_file():
        path.unlink()


def recover_response_from_checkpoint(cp: AgentCheckpoint) -> str:
    """Build a safe fallback answer from tool evidence after invoke failure.

    Does not call the LLM or tools. Prefer SQL summary when present; else RAG
    snippets; else a generic coordinator redirect.
    """
    parts: list[str] = []

    if cp.sql_text and "no HRV readings" not in (cp.sql_text or "").lower():
        # Keep the tool text but frame it as incomplete recovery.
        parts.append(
            "I had trouble finishing a full answer, but here is what your "
            "study HRV data shows:\n"
            f"{cp.sql_text}"
        )
    elif cp.sql_text:
        parts.append(cp.sql_text)

    if cp.rag_text:
        # Truncate RAG to avoid dumping huge context into the user reply.
        snippet = cp.rag_text.strip()
        if len(snippet) > 600:
            snippet = snippet[:597] + "..."
        parts.append(
            "From the uploaded research documents (partial, after a recovery):\n"
            f"{snippet}"
        )

    if not parts:
        return (
            "I ran into a temporary problem answering that. Please try again, "
            "or ask your research coordinator if it keeps happening."
        )

    parts.append(
        "Tip: if something still looks unclear, bring it up with your research "
        "coordinator."
    )
    cp.touch(AgentStage.RECOVERED)
    return "\n\n".join(parts)


def can_recover(cp: AgentCheckpoint) -> bool:
    """True when we have enough evidence to skip re-invoking the full agent."""
    return bool(cp.sql_text or cp.rag_text)
