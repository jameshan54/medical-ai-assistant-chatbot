"""Conversation CRUD for Phase 4 multi-turn product path."""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from modules.conversation_store import (
    ConversationError,
    conversation_policy_from_env,
    conversation_public_dict,
    create_conversation,
    delete_conversation,
    get_conversation_for_participant,
    purge_expired_conversations,
)
from modules.db import get_db
from logger import logger

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("/")
def create_conversation_endpoint(
    participant_code: str = Query("P001"),
    db: Session = Depends(get_db),
):
    conv = create_conversation(db, participant_code)
    return conversation_public_dict(conv, include_messages=False)


@router.get("/{conversation_id}")
def get_conversation_endpoint(
    conversation_id: str,
    participant_code: str = Query("P001"),
    db: Session = Depends(get_db),
):
    try:
        conv = get_conversation_for_participant(
            db,
            conversation_id,
            participant_code,
            load_messages=True,
        )
    except ConversationError as exc:
        return JSONResponse(status_code=exc.status_code, content={"error": str(exc)})
    return conversation_public_dict(conv, include_messages=True)


@router.delete("/{conversation_id}")
def delete_conversation_endpoint(
    conversation_id: str,
    participant_code: str = Query("P001"),
    db: Session = Depends(get_db),
):
    try:
        result = delete_conversation(db, conversation_id, participant_code)
    except ConversationError as exc:
        return JSONResponse(status_code=exc.status_code, content={"error": str(exc)})
    logger.info(
        "conversation deleted id=%s participant=%s",
        conversation_id,
        participant_code,
    )
    return result


@router.post("/purge_expired/")
def purge_expired_endpoint(
    db: Session = Depends(get_db),
):
    """Apply retention policy: hard-delete idle conversations past retention_days."""
    policy = conversation_policy_from_env()
    result = purge_expired_conversations(db, policy=policy)
    logger.info(
        "conversation purge purged=%s retention_days=%s",
        result["purged"],
        result["retention_days"],
    )
    return result
