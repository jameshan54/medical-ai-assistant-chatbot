"""Pydantic structured-output validation and safe fallbacks for agent results."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator


SAFE_VALIDATION_FALLBACK = (
    "I couldn't format a complete answer safely. Please try again, or ask "
    "your research coordinator if the problem continues."
)


class AgentResultModel(BaseModel):
    """Validated agent response payload (single- or multi-turn)."""

    response: str = Field(min_length=1)
    sources: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    measurement: dict[str, Any] | None = None
    trace: dict[str, Any] | None = None
    safety: dict[str, Any] | None = None
    reliability: dict[str, Any] | None = None
    escalation: dict[str, Any] | None = None
    recovered: bool = False
    request_id: str | None = None
    model: str | None = None
    conversation_id: str | None = None

    @field_validator("tools_used")
    @classmethod
    def _known_tools(cls, v: list[str]) -> list[str]:
        allowed = {"query_hrv_data", "search_research_docs"}
        return [t for t in v if t in allowed]

    @field_validator("response")
    @classmethod
    def _strip_response(cls, v: str) -> str:
        text = (v or "").strip()
        if not text:
            raise ValueError("empty response")
        return text


def validate_agent_result(payload: dict[str, Any]) -> tuple[AgentResultModel | None, dict[str, Any]]:
    """Validate payload; on failure return (None, safe fallback dict)."""
    try:
        model = AgentResultModel.model_validate(payload)
        return model, model.model_dump()
    except ValidationError as exc:
        fallback = {
            "response": SAFE_VALIDATION_FALLBACK,
            "sources": list(payload.get("sources") or []),
            "tools_used": [],
            "measurement": payload.get("measurement"),
            "safety": {
                **(payload.get("safety") or {}),
                "validation_error": True,
                "validation_detail": str(exc.errors()[:3]),
            },
            "reliability": payload.get("reliability"),
            "escalation": payload.get("escalation"),
            "recovered": bool(payload.get("recovered")),
            "request_id": payload.get("request_id"),
            "conversation_id": payload.get("conversation_id"),
            "validation_fallback": True,
        }
        return None, fallback
