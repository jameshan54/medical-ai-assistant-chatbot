"""Human-review escalation prototype for high-risk responses.

This is an **engineering prototype**, not a live clinical triage system.
No clinician is assumed to have reviewed escalated items. Do not store raw
personal HRV measurements in the queue.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from modules.runtime_safety import sanitize_for_logs


@dataclass
class EscalationRecord:
    """Prototype queue entry for human review."""

    escalation_id: str
    created_at: float
    reason: str
    risk_level: str
    violations: list[str] = field(default_factory=list)
    # Redacted snippets only — never full health payloads
    question_redacted: str = ""
    response_redacted: str = ""
    request_id: str | None = None
    status: str = "pending_review"  # prototype status only
    prototype: bool = True
    note: str = (
        "PROTOTYPE ONLY — no clinician review is implied or confirmed. "
        "Required clinical expert review items are listed in "
        "docs/hrv-medical-safety-policy.md §4."
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _queue_path() -> Path:
    raw = (os.getenv("HRV_ESCALATION_QUEUE") or "").strip()
    if raw:
        return Path(raw)
    return Path(tempfile.gettempdir()) / "hrv_escalation_queue.jsonl"


def enqueue_escalation(
    *,
    reason: str,
    risk_level: str,
    violations: list[str] | None = None,
    question: str = "",
    response: str = "",
    request_id: str | None = None,
) -> EscalationRecord:
    """Append a redacted escalation record to the prototype queue."""
    record = EscalationRecord(
        escalation_id=uuid.uuid4().hex[:12],
        created_at=time.time(),
        reason=reason,
        risk_level=risk_level,
        violations=list(violations or []),
        question_redacted=sanitize_for_logs(question, max_len=120),
        response_redacted=sanitize_for_logs(response, max_len=120),
        request_id=request_id,
    )
    path = _queue_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
    return record


def read_escalation_queue(*, limit: int = 50) -> list[dict[str, Any]]:
    path = _queue_path()
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(rows) >= limit:
                break
    return rows


def clear_escalation_queue_for_tests() -> None:
    """Test helper — remove the prototype queue file."""
    path = _queue_path()
    if path.is_file():
        path.unlink()
