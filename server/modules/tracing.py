"""Env-based LangSmith tracing. Missing keys warn and continue — never fail startup."""

from __future__ import annotations

import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from logger import logger

_SERVER_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_SERVER_ROOT / ".env")

DEFAULT_PROJECT = "medical-ai-assistant"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"true", "1", "yes"}


def tracing_requested() -> bool:
    return _truthy(os.getenv("LANGSMITH_TRACING")) or _truthy(
        os.getenv("LANGCHAIN_TRACING_V2")
    )


def _api_key() -> str | None:
    return os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")


def agent_run_config(
    *,
    run_name: str = "hrv_agent",
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LangChain invoke config so traces are filterable in LangSmith."""
    return {
        "run_name": run_name,
        "tags": list(tags or []),
        "metadata": dict(metadata or {}),
    }


def failure_diagnosis_tags(
    *,
    error_kind: str | None = None,
    stage: str | None = None,
    recovered: bool = False,
    safety_risk: str | None = None,
    retried: bool = False,
) -> list[str]:
    """Extra LangSmith tags for Phase 3B failure diagnosis (no PHI)."""
    tags: list[str] = ["phase3b"]
    if error_kind:
        tags.append(f"err_{error_kind}")
    if stage:
        tags.append(f"stage_{stage}")
    if recovered:
        tags.append("recovered")
    if safety_risk:
        tags.append(f"risk_{safety_risk}")
    if retried:
        tags.append("retried")
    return tags


def failure_diagnosis_metadata(
    *,
    request_id: str | None = None,
    error_kind: str | None = None,
    stage: str | None = None,
    retry_count: int = 0,
    recovered: bool = False,
    safety_risk: str | None = None,
    output_rewritten: bool = False,
) -> dict[str, Any]:
    """Compact metadata for LangSmith — never include raw HRV numbers."""
    return {
        "request_id": request_id,
        "error_kind": error_kind,
        "stage": stage,
        "retry_count": retry_count,
        "recovered": recovered,
        "safety_risk": safety_risk,
        "output_rewritten": output_rewritten,
        "phi_policy": "no_raw_hrv_numbers_in_trace_metadata",
    }


def without_tracing():
    """Disable LangSmith for nested LLM calls (RAGAS / judge)."""
    try:
        from langsmith import tracing_context

        return tracing_context(enabled=False)
    except ImportError:
        return nullcontext()


def init_langsmith() -> dict[str, Any]:
    """Enable auto-trace when env asks for it. Warn + disable if the API key is missing."""
    if not tracing_requested():
        return {"enabled": False, "reason": "tracing_off", "project": None}

    api_key = _api_key()
    if not api_key:
        logger.warning(
            "LangSmith tracing requested but LANGSMITH_API_KEY is missing; "
            "continuing without tracing"
        )
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        return {"enabled": False, "reason": "missing_api_key", "project": None}

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    if not os.getenv("LANGSMITH_API_KEY") and os.getenv("LANGCHAIN_API_KEY"):
        os.environ["LANGSMITH_API_KEY"] = os.environ["LANGCHAIN_API_KEY"]

    project = (
        os.getenv("LANGSMITH_PROJECT")
        or os.getenv("LANGCHAIN_PROJECT")
        or DEFAULT_PROJECT
    )
    os.environ["LANGSMITH_PROJECT"] = project

    try:
        from langsmith import Client

        Client()
    except Exception as exc:  # noqa: BLE001 — optional health check
        logger.warning("LangSmith client init warning (tracing still enabled): %s", exc)

    logger.info("LangSmith tracing enabled (project=%s)", project)
    return {"enabled": True, "reason": "ok", "project": project}
