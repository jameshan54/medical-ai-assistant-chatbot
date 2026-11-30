from fastapi import APIRouter, Form, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from modules.db import get_db
from modules.hrv_agent import arun_hrv_agent
from modules.runtime_safety import sanitize_for_logs
from logger import logger

router = APIRouter()


@router.post("/ask/")
async def ask_question(
    question: str = Form(...),
    participant_code: str = Form("P001"),
    db: Session = Depends(get_db),
):
    try:
        # Avoid logging raw personal health content / numeric claims.
        logger.info(
            "user query (redacted)=%s (participant=%s)",
            sanitize_for_logs(question, max_len=100),
            participant_code,
        )

        result = await arun_hrv_agent(
            question,
            db,
            participant_code,
            run_name="ask",
            ls_tags=["ask", "async"],
            ls_metadata={"participant_code": participant_code},
        )

        logger.info(
            "query successful (tools_used=%s risk=%s recovered=%s mode=%s)",
            result.get("tools_used", []),
            (result.get("safety") or {}).get("input_risk"),
            result.get("recovered"),
            (result.get("reliability") or {}).get("execution_mode"),
        )
        return result

    except Exception as e:
        logger.exception("Error processing question")
        return JSONResponse(status_code=500, content={"error": str(e)})
