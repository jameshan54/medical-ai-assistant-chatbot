from fastapi import APIRouter, Form, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from modules.conversation_store import (
    ConversationError,
    append_message,
    build_agent_history,
    conversation_policy_from_env,
    resolve_conversation,
)
from modules.db import get_db
from modules.hrv_agent import arun_hrv_agent
from modules.runtime_safety import sanitize_for_logs
from logger import logger


router = APIRouter()


@router.post("/ask/")
async def ask_question(
    question: str = Form(...),
    participant_code: str = Form("P001"),
    conversation_id: str | None = Form(None),
    db: Session = Depends(get_db),
):
    try:
        # Avoid logging raw personal health content / numeric claims.
        logger.info(
            "user query (redacted)=%s (participant=%s conversation=%s)",
            sanitize_for_logs(question, max_len=100),
            participant_code,
            conversation_id or "new",
        )

        policy = conversation_policy_from_env()
        cid = (conversation_id or "").strip() or None
        try:
            conversation = resolve_conversation(db, participant_code, cid)
        except ConversationError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": str(exc)},
            )

        append_message(
            db,
            conversation,
            role="user",
            content=question,
            policy=policy,
        )
        history = build_agent_history(db, conversation, policy=policy)

        result = await arun_hrv_agent(
            question,
            db,
            participant_code,
            run_name="ask",
            ls_tags=["ask", "async", "multi_turn"],
            ls_metadata={
                "participant_code": participant_code,
                "conversation_id": conversation.id,
            },
            history=history,
            conversation_id=conversation.id,
        )

        append_message(
            db,
            conversation,
            role="assistant",
            content=result.get("response") or "",
            tools_used=list(result.get("tools_used") or []),
            request_id=result.get("request_id"),
            policy=policy,
        )
        result["conversation_id"] = conversation.id

        logger.info(
            "query successful (tools_used=%s risk=%s recovered=%s mode=%s conv=%s)",
            result.get("tools_used", []),
            (result.get("safety") or {}).get("input_risk"),
            result.get("recovered"),
            (result.get("reliability") or {}).get("execution_mode"),
            conversation.id,
        )
        return result

    except Exception as e:
        logger.exception("Error processing question")
        return JSONResponse(status_code=500, content={"error": str(e)})
