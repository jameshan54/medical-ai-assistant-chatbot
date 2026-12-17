"""Phase 4 conversation persistence, ownership, context window, retention."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy.orm import Session, joinedload

from models.hrv import Conversation, ConversationMessage, Participant
from modules.csv_handlers import get_or_create_participant


class ConversationError(Exception):
    """Base error for conversation operations."""

    status_code: int = 400


class ConversationNotFoundError(ConversationError):
    status_code = 404


class ConversationOwnershipError(ConversationError):
    status_code = 403


@dataclass(frozen=True)
class ConversationPolicy:
    """Context, summary, and retention knobs (env-overridable)."""

    # Max prior user/assistant turns sent to the agent (not counting current question).
    max_history_messages: int = 12
    # Soft char budget for prior messages + summary fed to the model.
    max_history_chars: int = 24_000
    # When stored message count exceeds this, fold older turns into summary.
    summarize_after_messages: int = 24
    # Max characters kept in the rolling summary field.
    max_summary_chars: int = 4_000
    # Hard-delete conversations idle longer than this many days.
    retention_days: int = 90


def conversation_policy_from_env() -> ConversationPolicy:
    def _int(name: str, default: int) -> int:
        raw = os.getenv(name)
        if raw is None or raw.strip() == "":
            return default
        return int(raw)

    return ConversationPolicy(
        max_history_messages=_int("HRV_CONV_MAX_HISTORY_MESSAGES", 12),
        max_history_chars=_int("HRV_CONV_MAX_HISTORY_CHARS", 24_000),
        summarize_after_messages=_int("HRV_CONV_SUMMARIZE_AFTER", 24),
        max_summary_chars=_int("HRV_CONV_MAX_SUMMARY_CHARS", 4_000),
        retention_days=_int("HRV_CONV_RETENTION_DAYS", 90),
    )


def _new_conversation_id() -> str:
    return str(uuid.uuid4())


def create_conversation(db: Session, participant_code: str) -> Conversation:
    participant = get_or_create_participant(db, participant_code)
    conv = Conversation(id=_new_conversation_id(), participant_id=participant.id)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def get_conversation_for_participant(
    db: Session,
    conversation_id: str,
    participant_code: str,
    *,
    load_messages: bool = False,
) -> Conversation:
    q = db.query(Conversation).filter(Conversation.id == conversation_id)
    if load_messages:
        q = q.options(joinedload(Conversation.messages))
    conv = q.first()
    if conv is None:
        raise ConversationNotFoundError(f"conversation {conversation_id!r} not found")

    owner = (
        db.query(Participant)
        .filter(Participant.id == conv.participant_id)
        .first()
    )
    if owner is None or owner.participant_code != participant_code:
        raise ConversationOwnershipError(
            "conversation does not belong to this participant"
        )
    return conv


def resolve_conversation(
    db: Session,
    participant_code: str,
    conversation_id: str | None,
) -> Conversation:
    """Return existing owned conversation or create a new one."""
    if conversation_id:
        return get_conversation_for_participant(
            db, conversation_id, participant_code, load_messages=True
        )
    return create_conversation(db, participant_code)


def append_message(
    db: Session,
    conversation: Conversation,
    *,
    role: str,
    content: str,
    tools_used: list[str] | None = None,
    request_id: str | None = None,
    policy: ConversationPolicy | None = None,
) -> ConversationMessage:
    if role not in {"user", "assistant"}:
        raise ValueError(f"invalid message role: {role!r}")

    msg = ConversationMessage(
        conversation_id=conversation.id,
        role=role,
        content=content,
        tools_used_json=json.dumps(tools_used or []) if tools_used else None,
        request_id=request_id,
    )
    db.add(msg)
    conversation.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(msg)
    db.refresh(conversation)

    maybe_update_summary(db, conversation, policy=policy or conversation_policy_from_env())
    return msg


def list_messages(db: Session, conversation: Conversation) -> list[ConversationMessage]:
    return (
        db.query(ConversationMessage)
        .filter(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.id.asc())
        .all()
    )


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def build_extractive_summary(
    older: list[ConversationMessage],
    *,
    max_chars: int,
) -> str:
    """Deterministic fold of older turns (no extra LLM call)."""
    lines: list[str] = []
    for m in older:
        label = "User" if m.role == "user" else "Assistant"
        lines.append(f"{label}: {_truncate(m.content, 240)}")
    blob = "\n".join(lines).strip()
    if not blob:
        return ""
    header = "Earlier conversation (compressed; do not treat numbers as current facts):\n"
    return _truncate(header + blob, max_chars)


def maybe_update_summary(
    db: Session,
    conversation: Conversation,
    *,
    policy: ConversationPolicy,
) -> None:
    messages = list_messages(db, conversation)
    if len(messages) <= policy.summarize_after_messages:
        return

    keep = max(policy.max_history_messages, 4)
    if len(messages) <= keep:
        return
    older = messages[:-keep]
    summary = build_extractive_summary(older, max_chars=policy.max_summary_chars)
    if summary and summary != (conversation.summary or ""):
        conversation.summary = summary
        conversation.updated_at = datetime.utcnow()
        db.commit()


def select_history_for_agent(
    messages: list[ConversationMessage],
    *,
    summary: str | None,
    policy: ConversationPolicy,
    exclude_trailing_user: bool = True,
) -> tuple[str | None, list[ConversationMessage]]:
    """Pick summary + prior messages that fit the context window.

    When ``exclude_trailing_user`` is True, drops a final user message so the
    caller can pass the live question separately (after append-before-invoke).
    """
    prior = list(messages)
    if exclude_trailing_user and prior and prior[-1].role == "user":
        prior = prior[:-1]

    if len(prior) > policy.max_history_messages:
        prior = prior[-policy.max_history_messages :]

    budget = policy.max_history_chars
    used_summary = None
    if summary:
        used_summary = _truncate(summary, min(policy.max_summary_chars, budget // 3))
        budget -= len(used_summary)

    selected: list[ConversationMessage] = []
    running = 0
    for m in reversed(prior):
        n = len(m.content or "")
        if selected and running + n > budget:
            break
        selected.append(m)
        running += n
    selected.reverse()
    return used_summary, selected


def to_langchain_messages(
    *,
    summary: str | None,
    history: list[ConversationMessage],
) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    if summary:
        out.append(
            HumanMessage(
                content=(
                    "[Conversation context for reference only]\n"
                    f"{summary}\n"
                    "[End context — re-query tools for any personal HRV numbers.]"
                )
            )
        )
        out.append(
            AIMessage(
                content=(
                    "Understood. I will use that only for linguistic context and "
                    "will call tools again for current personal values."
                )
            )
        )
    for m in history:
        if m.role == "user":
            out.append(HumanMessage(content=m.content))
        elif m.role == "assistant":
            out.append(AIMessage(content=m.content))
    return out


def build_agent_history(
    db: Session,
    conversation: Conversation,
    *,
    policy: ConversationPolicy | None = None,
) -> list[BaseMessage]:
    policy = policy or conversation_policy_from_env()
    messages = list_messages(db, conversation)
    summary, history = select_history_for_agent(
        messages,
        summary=conversation.summary,
        policy=policy,
        exclude_trailing_user=True,
    )
    return to_langchain_messages(summary=summary, history=history)


def delete_conversation(
    db: Session,
    conversation_id: str,
    participant_code: str,
) -> dict[str, Any]:
    conv = get_conversation_for_participant(
        db, conversation_id, participant_code, load_messages=False
    )
    cid = conv.id
    db.delete(conv)
    db.commit()
    return {"deleted": True, "conversation_id": cid}


def purge_expired_conversations(
    db: Session,
    *,
    policy: ConversationPolicy | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Hard-delete conversations with updated_at older than retention_days."""
    policy = policy or conversation_policy_from_env()
    now = now or datetime.utcnow()
    cutoff = now - timedelta(days=policy.retention_days)
    expired = (
        db.query(Conversation)
        .filter(Conversation.updated_at < cutoff)
        .all()
    )
    ids = [c.id for c in expired]
    for c in expired:
        db.delete(c)
    db.commit()
    return {
        "purged": len(ids),
        "retention_days": policy.retention_days,
        "cutoff": cutoff.isoformat() + "Z",
        "conversation_ids": ids,
    }


def conversation_public_dict(
    conversation: Conversation,
    *,
    include_messages: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "conversation_id": conversation.id,
        "summary": conversation.summary,
        "created_at": conversation.created_at.isoformat() + "Z"
        if conversation.created_at
        else None,
        "updated_at": conversation.updated_at.isoformat() + "Z"
        if conversation.updated_at
        else None,
    }
    if include_messages:
        msgs = conversation.messages or []
        payload["messages"] = [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "tools_used": m.tools_used(),
                "request_id": m.request_id,
                "created_at": m.created_at.isoformat() + "Z"
                if m.created_at
                else None,
            }
            for m in msgs
        ]
    return payload
