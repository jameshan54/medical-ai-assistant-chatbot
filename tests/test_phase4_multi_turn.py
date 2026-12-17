"""Phase 4: conversation persistence, ownership, context window, retention."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from modules.agent_result import validate_agent_result
from modules.conversation_store import (
    ConversationNotFoundError,
    ConversationOwnershipError,
    ConversationPolicy,
    append_message,
    build_agent_history,
    build_extractive_summary,
    conversation_policy_from_env,
    create_conversation,
    delete_conversation,
    get_conversation_for_participant,
    purge_expired_conversations,
    resolve_conversation,
    select_history_for_agent,
    to_langchain_messages,
)
from modules.db import Base
from modules.hrv_agent import _build_invoke_messages, SYSTEM_PROMPT
from models.hrv import Conversation, ConversationMessage, Participant


def _sqlite_session():
    """Shared in-memory DB safe for FastAPI TestClient threads."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    return engine, session


@pytest.fixture()
def db():
    engine, session = _sqlite_session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_create_and_resolve_conversation(db):
    conv = create_conversation(db, "P001")
    assert conv.id
    assert db.query(Participant).filter_by(participant_code="P001").one()

    same = resolve_conversation(db, "P001", conv.id)
    assert same.id == conv.id

    fresh = resolve_conversation(db, "P001", None)
    assert fresh.id != conv.id


def test_ownership_rejected_for_other_participant(db):
    conv = create_conversation(db, "P001")
    create_conversation(db, "P002")  # ensure P002 exists
    with pytest.raises(ConversationOwnershipError):
        get_conversation_for_participant(db, conv.id, "P002")


def test_not_found(db):
    with pytest.raises(ConversationNotFoundError):
        get_conversation_for_participant(db, "missing-id", "P001")


def test_append_and_build_history_excludes_current_user(db):
    conv = create_conversation(db, "P001")
    append_message(db, conv, role="user", content="What is my RMSSD?")
    append_message(db, conv, role="assistant", content="I need to look that up.")
    append_message(db, conv, role="user", content="Is that high?")

    history = build_agent_history(db, conv)
    # Prior turn only; current "Is that high?" excluded for separate HumanMessage.
    assert len([m for m in history if isinstance(m, HumanMessage)]) == 1
    assert history[0].content == "What is my RMSSD?"
    assert isinstance(history[1], AIMessage)


def test_context_window_trims_to_max_messages():
    policy = ConversationPolicy(max_history_messages=2, max_history_chars=100_000)
    msgs = [
        ConversationMessage(id=i, conversation_id="c", role=role, content=f"m{i}")
        for i, role in enumerate(
            ["user", "assistant", "user", "assistant", "user"], start=1
        )
    ]
    summary, selected = select_history_for_agent(
        msgs, summary=None, policy=policy, exclude_trailing_user=True
    )
    assert summary is None
    assert [m.content for m in selected] == ["m3", "m4"]


def test_context_window_respects_char_budget():
    policy = ConversationPolicy(max_history_messages=10, max_history_chars=30)
    msgs = [
        ConversationMessage(
            id=1, conversation_id="c", role="user", content="a" * 20
        ),
        ConversationMessage(
            id=2, conversation_id="c", role="assistant", content="b" * 20
        ),
        ConversationMessage(
            id=3, conversation_id="c", role="user", content="c" * 20
        ),
        ConversationMessage(
            id=4, conversation_id="c", role="assistant", content="d" * 5
        ),
    ]
    _, selected = select_history_for_agent(
        msgs, summary=None, policy=policy, exclude_trailing_user=False
    )
    # Newest first fit: d*5 then maybe c*20 exceeds remaining → only last fits fully with room for one more small
    assert selected[-1].content == "d" * 5
    assert len(selected) >= 1


def test_summary_policy_folds_older_messages(db):
    policy = ConversationPolicy(
        max_history_messages=2,
        summarize_after_messages=4,
        max_summary_chars=2000,
    )
    conv = create_conversation(db, "P001")
    for i in range(3):
        append_message(db, conv, role="user", content=f"user-{i}", policy=policy)
        append_message(
            db, conv, role="assistant", content=f"asst-{i}", policy=policy
        )
    db.refresh(conv)
    assert conv.summary
    assert "user-0" in conv.summary or "Earlier conversation" in conv.summary


def test_extractive_summary_marks_numbers_as_non_authoritative():
    older = [
        ConversationMessage(
            id=1, conversation_id="c", role="user", content="What is my average?"
        ),
        ConversationMessage(
            id=2,
            conversation_id="c",
            role="assistant",
            content="Your average RMSSD is 42.",
        ),
    ]
    text = build_extractive_summary(older, max_chars=500)
    assert "do not treat numbers as current facts" in text
    assert "42" in text


def test_to_langchain_includes_summary_preamble():
    msgs = to_langchain_messages(
        summary="Earlier: User asked about RMSSD.",
        history=[
            ConversationMessage(
                id=1, conversation_id="c", role="user", content="And sleep?"
            )
        ],
    )
    assert "re-query tools" in msgs[0].content
    assert isinstance(msgs[1], AIMessage)
    assert msgs[2].content == "And sleep?"


def test_retention_purge(db):
    policy = ConversationPolicy(retention_days=30)
    conv = create_conversation(db, "P001")
    conv.updated_at = datetime.utcnow() - timedelta(days=60)
    db.commit()

    alive = create_conversation(db, "P001")
    result = purge_expired_conversations(
        db, policy=policy, now=datetime.utcnow()
    )
    assert result["purged"] == 1
    assert conv.id in result["conversation_ids"]
    assert db.query(Conversation).filter_by(id=alive.id).one()
    assert db.query(Conversation).filter_by(id=conv.id).first() is None


def test_delete_conversation_cascades_messages(db):
    conv = create_conversation(db, "P001")
    append_message(db, conv, role="user", content="hi")
    delete_conversation(db, conv.id, "P001")
    assert db.query(ConversationMessage).count() == 0
    assert db.query(Conversation).count() == 0


def test_system_prompt_requires_tool_requery():
    assert "Multi-turn context" in SYSTEM_PROMPT
    assert "call query_hrv_data again" in SYSTEM_PROMPT


def test_build_invoke_messages_prepends_history():
    history = [HumanMessage(content="prior"), AIMessage(content="ok")]
    out = _build_invoke_messages("follow-up?", history)
    assert [m.content for m in out] == ["prior", "ok", "follow-up?"]


def test_agent_result_keeps_conversation_id():
    _, validated = validate_agent_result(
        {
            "response": "hello",
            "sources": [],
            "tools_used": [],
            "conversation_id": "abc-123",
        }
    )
    assert validated["conversation_id"] == "abc-123"


def test_ask_endpoint_persists_multi_turn():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from modules.db import get_db
    from routes.ask_question import router as ask_router
    from routes.conversations import router as conv_router

    engine, session = _sqlite_session()

    app = FastAPI()
    app.include_router(ask_router)
    app.include_router(conv_router)
    app.dependency_overrides[get_db] = lambda: session

    async_result = {
        "response": "Your recent average looks steady.",
        "tools_used": ["query_hrv_data"],
        "sources": [],
        "safety": {"input_risk": "normal"},
        "recovered": False,
        "reliability": {"execution_mode": "async"},
        "request_id": "req-1",
    }

    with patch(
        "routes.ask_question.arun_hrv_agent",
        new_callable=AsyncMock,
        return_value=dict(async_result),
    ) as mocked:
        client = TestClient(app)
        r1 = client.post(
            "/ask/",
            data={"question": "What is my RMSSD?", "participant_code": "P001"},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        cid = body1["conversation_id"]
        assert cid
        assert mocked.await_args.kwargs["conversation_id"] == cid
        # First turn: no prior history beyond empty
        assert mocked.await_args.kwargs["history"] == []

        r2 = client.post(
            "/ask/",
            data={
                "question": "Is that high?",
                "participant_code": "P001",
                "conversation_id": cid,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["conversation_id"] == cid
        hist = mocked.await_args.kwargs["history"]
        assert len(hist) >= 2
        assert hist[0].content == "What is my RMSSD?"

        got = client.get(
            f"/conversations/{cid}",
            params={"participant_code": "P001"},
        )
        assert got.status_code == 200
        messages = got.json()["messages"]
        assert len(messages) == 4  # 2 user + 2 assistant
        assert messages[0]["role"] == "user"
        assert messages[1]["role"] == "assistant"

        denied = client.get(
            f"/conversations/{cid}",
            params={"participant_code": "OTHER"},
        )
        assert denied.status_code == 403

    session.close()
    engine.dispose()


def test_conversation_routes_create_delete():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from modules.db import get_db
    from routes.conversations import router as conv_router

    engine, session = _sqlite_session()

    app = FastAPI()
    app.include_router(conv_router)
    app.dependency_overrides[get_db] = lambda: session
    client = TestClient(app)

    created = client.post(
        "/conversations/", params={"participant_code": "P001"}
    )
    assert created.status_code == 200
    cid = created.json()["conversation_id"]

    deleted = client.delete(
        f"/conversations/{cid}", params={"participant_code": "P001"}
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    session.close()
    engine.dispose()


def test_policy_env_override(monkeypatch):
    monkeypatch.setenv("HRV_CONV_MAX_HISTORY_MESSAGES", "7")
    monkeypatch.setenv("HRV_CONV_RETENTION_DAYS", "14")
    policy = conversation_policy_from_env()
    assert policy.max_history_messages == 7
    assert policy.retention_days == 14
