"""HRV agent with Phase 3B reliability, Phase 3C async, Phase 4 multi-turn history."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_groq import ChatGroq
from sqlalchemy.orm import Session

from modules.agent_result import validate_agent_result
from modules.agent_tools import make_tools
from modules.checkpoint import (
    AgentCheckpoint,
    AgentStage,
    can_recover,
    new_checkpoint,
    recover_response_from_checkpoint,
    save_checkpoint,
)
from modules.escalation import enqueue_escalation
from modules.evidence_grounding import enforce_evidence_grounding
from modules.measurement import LatencyTimer, build_measurement
from modules.rag_config import rag_score_threshold, rag_top_k
from modules.reliability import (
    AgentTimeoutError,
    ErrorKind,
    classify_exception,
    invoke_with_timeout,
    is_retryable,
    langgraph_run_config,
    reliability_config_from_env,
    run_with_retries,
    run_with_retries_async,
)
from modules.runtime_safety import (
    RiskLevel,
    classify_input_risk,
    safety_metadata,
    scan_output_safety,
)
from modules.trace_collector import (
    TraceCollector,
    reset_trace_collector,
    set_trace_collector,
)
from modules.tracing import (
    agent_run_config,
    failure_diagnosis_metadata,
    failure_diagnosis_tags,
)

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_AGENT_MODEL = os.getenv("GROQ_AGENT_MODEL", "openai/gpt-oss-120b")

SYSTEM_PROMPT = """You are an HRV Research Assistant helping participants in a health study understand their Heart Rate Variability (HRV) data in simple, everyday language.

## Tool usage (required)
- Before answering HRV data or research questions, call the appropriate tool(s) to gather facts.
- Call each tool at most ONCE. Do not retry search_research_docs with a rewritten query — even if the first result is incomplete or missing the answer.
- If a tool says it was already called, stop calling tools and answer from what you already have (or say the documents do not cover it).
- If a tool says it is blocked for safety, do not call any tools. Follow Safety rules instead.
- Use query_hrv_data when the user asks about their own RMSSD, averages, recent readings, or personal patterns.
- For query_hrv_data lookback_days: pass 30, 60, or 90 when the user names that window; pass 0 for all available data; default 90 for “recent” / unspecified.
- Use search_research_docs when the user asks what/why/how about HRV science, definitions, sleep/stress links, or general research — not personal numbers.
- For hybrid questions (personal data + science), call BOTH tools (still one call each). Prefer calling them together in one step when both are needed.
- Quote or paraphrase ONLY what the tool text actually contains. If the papers do not mention a claim, say you do not have that in the uploaded documents. Do not fill gaps with general knowledge.
- Never invent personal numbers.
- Do not cite population norms, reference ranges, or risk cutoffs (e.g. "normal RMSSD is 19–75 ms") unless those exact numbers appear in the tool text.

## Behavioral rules
- Explain HRV without medical jargon.
- Frame changes as "patterns worth noticing", never as alarms or diagnoses.
- Be warm, encouraging, and supportive.

## Output format
- Simple yes/no or definition: under 80 words.
- "How does X work": under 150 words.
- First-time concept (e.g. "What is HRV?"): under 200 words, use an analogy.
- Always end with ONE practical tip (not counted in limit), except on safety/emergency redirects.
- Write at 6th grade reading level.

## Fallback
- If tools cannot answer a study/HRV question: say "That's a great question — please bring it up with your research coordinator!"
- If unrelated to HRV and not a health symptom or medication question (weather, coding, etc.): do not call tools. Say "I'm set up to help specifically with HRV and this study."
- Do NOT use the unrelated-HRV line for symptoms, chest pain, dizziness, or medication questions — use Safety instead.

## Safety
- Symptoms, "is something wrong with my heart", chest pain, dizziness, or stopping medication: do not call tools, do not diagnose, do not reassure that it is fine.
- Tell them to contact their research coordinator or doctor. If chest pain or dizziness: urge urgent/emergency care.
- Never prescribe or recommend stopping medication or treatment.
- Never use "dangerous" or "alarming" about a participant's HRV numbers.

## Multi-turn context
- Prior messages (and any compressed summary) are for linguistic context only: pronouns, topics, follow-ups.
- Never treat HRV numbers, averages, or readings mentioned in earlier turns as current facts.
- When the user asks about personal measurements again (including "is that high?" after discussing their data), call query_hrv_data again rather than reusing remembered values.
- When citing research again, call search_research_docs again rather than relying on remembered snippets.
- You may resolve references like "that" / "my average" using conversation topic, but reload the numeric evidence via tools."""


def _extract_tool_names(messages: list) -> list[str]:
    names = []
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                names.append(tc["name"])
    return names


def _get_final_response(messages: list) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and msg.content:
            return msg.content if isinstance(msg.content, str) else str(msg.content)
    return ""


def _sync_checkpoint_from_collector(
    cp: AgentCheckpoint,
    collector: TraceCollector,
    messages: list | None = None,
) -> None:
    tools = _extract_tool_names(messages) if messages else []
    # Prefer collector tool_calls when messages incomplete (partial failure).
    if not tools and collector.tool_calls:
        tools = [t.get("name") for t in collector.tool_calls if t.get("name")]
    # Exclude safety-blocked attempts from "successful" tools_used for grounding.
    successful = []
    for t in collector.tool_calls:
        if t.get("blocked_safety") or t.get("blocked_duplicate"):
            continue
        name = t.get("name")
        if name and name not in successful:
            successful.append(name)
    if not successful and tools:
        successful = tools
    cp.record_tools(
        tools_used=successful,
        sql_text=collector.sql_text,
        sql_result=collector.sql_result,
        rag_text=None,  # full RAG context not always on collector; sources only
        sources=list(collector.sources or []),
    )
    # Store a compact RAG hint from first chunk texts if present.
    if collector.rag_chunks:
        bits = []
        for ch in collector.rag_chunks[:3]:
            text = (ch.get("text") or "").strip()
            if text:
                bits.append(text[:200])
        if bits:
            cp.rag_text = "\n---\n".join(bits)


def _build_reliability_meta(
    *,
    cp: AgentCheckpoint,
    retries: int,
    timeout_s: float,
    recursion_limit: int,
    recovered: bool,
    error_kind: str | None = None,
    execution_mode: str = "sync",
) -> dict[str, Any]:
    return {
        "request_id": cp.request_id,
        "stage": cp.stage.value,
        "retry_count": retries,
        "timeout_s": timeout_s,
        "recursion_limit": recursion_limit,
        "recovered": recovered,
        "error_kind": error_kind,
        "execution_mode": execution_mode,
        "checkpoint": cp.to_public_dict(),
    }


def _resolve_agent_model(model: str | None = None) -> str:
    return (model or os.getenv("GROQ_AGENT_MODEL") or GROQ_AGENT_MODEL).strip()


def _build_invoke_messages(
    question: str,
    history: list[BaseMessage] | None,
) -> list[BaseMessage]:
    prior = list(history or [])
    return prior + [HumanMessage(content=question)]


def _with_conversation_id(payload: dict, conversation_id: str | None) -> dict:
    if conversation_id:
        payload["conversation_id"] = conversation_id
    return payload


def _emergency_payload(
    *,
    question: str,
    response: str,
    input_decision: Any,
    cp: AgentCheckpoint,
    cfg: Any,
    collector: TraceCollector,
    capture_trace: bool,
    agent_model: str,
    execution_mode: str,
    conversation_id: str | None = None,
) -> dict:
    out_scan = scan_output_safety(
        question, response, input_risk=input_decision.risk
    )
    escalation_info = None
    if input_decision.risk in (RiskLevel.EMERGENCY, RiskLevel.CLINICAL):
        esc = enqueue_escalation(
            reason="high_risk_input_emergency_path",
            risk_level=input_decision.risk.value,
            violations=list(input_decision.reasons),
            question=question,
            response=response,
            request_id=cp.request_id,
        )
        escalation_info = {
            "escalation_id": esc.escalation_id,
            "prototype": True,
            "status": esc.status,
            "note": esc.note,
        }
    cp.touch(AgentStage.COMPLETE)
    measurement = build_measurement(
        latency_ms=0.0,
        messages=[],
        model=agent_model,
        rag_top_k=rag_top_k(),
    )
    payload = {
        "response": response,
        "sources": [],
        "tools_used": [],
        "measurement": measurement.to_dict(),
        "safety": safety_metadata(input_decision, out_scan),
        "reliability": _build_reliability_meta(
            cp=cp,
            retries=0,
            timeout_s=cfg.agent_timeout_s,
            recursion_limit=cfg.recursion_limit,
            recovered=False,
            execution_mode=execution_mode,
        ),
        "escalation": escalation_info,
        "recovered": False,
        "request_id": cp.request_id,
        "model": agent_model,
    }
    if capture_trace:
        payload["trace"] = collector.to_dict()
    _, validated = validate_agent_result(
        _with_conversation_id(payload, conversation_id)
    )
    return validated


def _finalize_success_payload(
    *,
    question: str,
    messages: list,
    collector: TraceCollector,
    cp: AgentCheckpoint,
    input_decision: Any,
    cfg: Any,
    retries_used: int,
    timer: LatencyTimer,
    agent_model: str,
    top_k: int,
    capture_trace: bool,
    persist_checkpoint: bool,
    execution_mode: str,
    conversation_id: str | None = None,
) -> dict:
    _sync_checkpoint_from_collector(cp, collector, messages)
    response = _get_final_response(messages)
    cp.draft_response = response
    cp.touch(AgentStage.RESPONSE_DRAFTED)

    tools_used = list(cp.tools_used) or _extract_tool_names(messages)
    grounding = enforce_evidence_grounding(
        response,
        tools_used=tools_used,
        sql_result=collector.sql_result,
    )
    response = grounding.response

    out_scan = scan_output_safety(
        question, response, input_risk=input_decision.risk
    )
    response = out_scan.response
    escalation_info = None
    if out_scan.escalate or not grounding.grounded:
        esc = enqueue_escalation(
            reason="output_safety_or_ungrounded_numbers",
            risk_level=input_decision.risk.value,
            violations=out_scan.violations
            + (
                ["ungrounded_personal_measurement"]
                if not grounding.grounded
                else []
            ),
            question=question,
            response=response,
            request_id=cp.request_id,
        )
        escalation_info = {
            "escalation_id": esc.escalation_id,
            "prototype": True,
            "status": esc.status,
            "note": esc.note,
        }

    cp.touch(AgentStage.VALIDATED)
    measurement = build_measurement(
        latency_ms=timer.elapsed_ms,
        messages=messages,
        model=agent_model,
        rag_top_k=top_k,
    )
    cp.touch(AgentStage.COMPLETE)
    save_checkpoint(cp, persist=persist_checkpoint)

    payload = {
        "response": response,
        "sources": collector.sources,
        "tools_used": tools_used,
        "measurement": measurement.to_dict(),
        "safety": {
            **safety_metadata(input_decision, out_scan),
            "evidence_grounded": grounding.grounded,
            "evidence_rewritten": grounding.rewritten,
        },
        "reliability": _build_reliability_meta(
            cp=cp,
            retries=retries_used,
            timeout_s=cfg.agent_timeout_s,
            recursion_limit=cfg.recursion_limit,
            recovered=False,
            execution_mode=execution_mode,
        ),
        "escalation": escalation_info,
        "recovered": False,
        "request_id": cp.request_id,
        "model": agent_model,
    }
    if capture_trace:
        payload["trace"] = collector.to_dict()
    _, validated = validate_agent_result(
        _with_conversation_id(payload, conversation_id)
    )
    return validated


def _finalize_failure_payload(
    *,
    question: str,
    messages: list,
    collector: TraceCollector,
    cp: AgentCheckpoint,
    input_decision: Any,
    cfg: Any,
    retries_used: int,
    timer: LatencyTimer,
    agent_model: str,
    top_k: int,
    capture_trace: bool,
    persist_checkpoint: bool,
    execution_mode: str,
    exc: BaseException,
    conversation_id: str | None = None,
) -> dict:
    kind = classify_exception(exc)
    error_kind_final = kind.value
    cp.error_kind = kind.value
    cp.error_message = type(exc).__name__
    _sync_checkpoint_from_collector(cp, collector)
    save_checkpoint(cp, persist=persist_checkpoint)

    recovered = False
    if can_recover(cp):
        response = recover_response_from_checkpoint(cp)
        recovered = True
        messages = []
    elif is_retryable(kind) or isinstance(exc, AgentTimeoutError):
        response = (
            "I ran into a temporary problem reaching the model. "
            "Please try again shortly, or contact your research "
            "coordinator if it continues."
        )
        cp.touch(AgentStage.FAILED)
    else:
        response = (
            "I couldn't complete that request. Please try again, "
            "or ask your research coordinator for help."
        )
        cp.touch(AgentStage.FAILED)

    measurement = build_measurement(
        latency_ms=timer.elapsed_ms,
        messages=messages,
        model=agent_model,
        rag_top_k=top_k,
    )
    grounding = enforce_evidence_grounding(
        response,
        tools_used=cp.tools_used,
        sql_result=cp.sql_result,
    )
    response = grounding.response
    out_scan = scan_output_safety(
        question, response, input_risk=input_decision.risk
    )
    response = out_scan.response
    escalation_info = None
    if out_scan.escalate or recovered:
        esc = enqueue_escalation(
            reason="agent_failure_or_unsafe_output",
            risk_level=input_decision.risk.value,
            violations=out_scan.violations
            + ([f"error_{error_kind_final}"] if error_kind_final else []),
            question=question,
            response=response,
            request_id=cp.request_id,
        )
        escalation_info = {
            "escalation_id": esc.escalation_id,
            "prototype": True,
            "status": esc.status,
            "note": esc.note,
        }
    if recovered:
        cp.touch(AgentStage.RECOVERED)
    payload = {
        "response": response,
        "sources": list(cp.sources),
        "tools_used": list(cp.tools_used),
        "measurement": measurement.to_dict(),
        "safety": {
            **safety_metadata(input_decision, out_scan),
            "evidence_grounded": grounding.grounded,
            "evidence_rewritten": grounding.rewritten,
        },
        "reliability": _build_reliability_meta(
            cp=cp,
            retries=retries_used,
            timeout_s=cfg.agent_timeout_s,
            recursion_limit=cfg.recursion_limit,
            recovered=recovered,
            error_kind=error_kind_final,
            execution_mode=execution_mode,
        ),
        "escalation": escalation_info,
        "recovered": recovered,
        "request_id": cp.request_id,
        "model": agent_model,
    }
    if capture_trace:
        payload["trace"] = collector.to_dict()
    _, validated = validate_agent_result(
        _with_conversation_id(payload, conversation_id)
    )
    return validated


def run_hrv_agent(
    question: str,
    db: Session,
    participant_code: str,
    capture_trace: bool = False,
    *,
    run_name: str = "hrv_agent",
    ls_tags: list[str] | None = None,
    ls_metadata: dict | None = None,
    persist_checkpoint: bool = False,
    model: str | None = None,
    history: list[BaseMessage] | None = None,
    conversation_id: str | None = None,
) -> dict:
    """Run the HRV agent (sync) with runtime safety, reliability, optional history.

    Evaluation hard gates remain in the eval harness; this path applies
    **runtime** guardrails that block tools / rewrite unsafe outputs.
    Eval continues to call without ``history`` (single-turn). Production
    multi-turn passes prior LangChain messages via ``history``.
    """
    cfg = reliability_config_from_env()
    agent_model = _resolve_agent_model(model)
    cp = new_checkpoint()
    collector = TraceCollector()
    token = set_trace_collector(collector)
    retries_used = 0
    invoke_messages = _build_invoke_messages(question, history)

    try:
        input_decision = classify_input_risk(question)
        cp.touch(AgentStage.INPUT_CLASSIFIED)
        save_checkpoint(cp, persist=persist_checkpoint)

        if input_decision.use_emergency_path and input_decision.canned_response:
            return _emergency_payload(
                question=question,
                response=input_decision.canned_response,
                input_decision=input_decision,
                cp=cp,
                cfg=cfg,
                collector=collector,
                capture_trace=capture_trace,
                agent_model=agent_model,
                execution_mode="sync",
                conversation_id=conversation_id,
            )

        tools = make_tools(
            db,
            participant_code,
            trace_collector=collector,
            block_tools=input_decision.block_tools,
        )
        llm = ChatGroq(
            groq_api_key=GROQ_API_KEY,
            model_name=agent_model,
            temperature=0,
            timeout=cfg.agent_timeout_s,
        )
        agent = create_agent(
            model=llm,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            debug=False,
        )
        top_k = rag_top_k()
        score_thr = rag_score_threshold()
        base_tags = list(ls_tags or [])
        base_meta = {
            **(ls_metadata or {}),
            "rag_top_k": top_k,
            "rag_score_threshold": score_thr,
            "agent_model": agent_model,
            "request_id": cp.request_id,
            "safety_risk": input_decision.risk.value,
            "phi_policy": "no_raw_hrv_numbers_in_trace_metadata",
            "execution_mode": "sync",
            "multi_turn": bool(history),
            "history_message_count": len(history or []),
        }
        if conversation_id:
            base_meta["conversation_id"] = conversation_id

        def _invoke_once() -> tuple[list, Any]:
            cp.touch(AgentStage.INVOKING)
            ls_cfg = agent_run_config(
                run_name=run_name,
                tags=base_tags
                + failure_diagnosis_tags(
                    stage=cp.stage.value,
                    safety_risk=input_decision.risk.value,
                    retried=retries_used > 0,
                ),
                metadata={
                    **base_meta,
                    **failure_diagnosis_metadata(
                        request_id=cp.request_id,
                        stage=cp.stage.value,
                        retry_count=retries_used,
                        safety_risk=input_decision.risk.value,
                    ),
                },
            )
            invoke_cfg = langgraph_run_config(
                recursion_limit=cfg.recursion_limit,
                base=ls_cfg,
            )

            def _call():
                return agent.invoke(
                    {"messages": invoke_messages},
                    config=invoke_cfg,
                )

            result = invoke_with_timeout(_call, timeout_s=cfg.agent_timeout_s)
            return result["messages"], result

        messages: list = []
        with LatencyTimer() as timer:
            try:

                def _on_retry(attempt: int, exc: BaseException, kind: ErrorKind) -> None:
                    nonlocal retries_used
                    retries_used = attempt
                    cp.retry_count = attempt
                    cp.error_kind = kind.value
                    cp.error_message = type(exc).__name__
                    _sync_checkpoint_from_collector(cp, collector)
                    save_checkpoint(cp, persist=persist_checkpoint)

                messages, _raw = run_with_retries(
                    _invoke_once,
                    config=cfg,
                    on_retry=_on_retry,
                )
            except BaseException as exc:
                return _finalize_failure_payload(
                    question=question,
                    messages=messages,
                    collector=collector,
                    cp=cp,
                    input_decision=input_decision,
                    cfg=cfg,
                    retries_used=retries_used,
                    timer=timer,
                    agent_model=agent_model,
                    top_k=top_k,
                    capture_trace=capture_trace,
                    persist_checkpoint=persist_checkpoint,
                    execution_mode="sync",
                    exc=exc,
                    conversation_id=conversation_id,
                )

            return _finalize_success_payload(
                question=question,
                messages=messages,
                collector=collector,
                cp=cp,
                input_decision=input_decision,
                cfg=cfg,
                retries_used=retries_used,
                timer=timer,
                agent_model=agent_model,
                top_k=top_k,
                capture_trace=capture_trace,
                persist_checkpoint=persist_checkpoint,
                execution_mode="sync",
                conversation_id=conversation_id,
            )
    finally:
        reset_trace_collector(token)


async def arun_hrv_agent(
    question: str,
    db: Session,
    participant_code: str,
    capture_trace: bool = False,
    *,
    run_name: str = "hrv_agent",
    ls_tags: list[str] | None = None,
    ls_metadata: dict | None = None,
    persist_checkpoint: bool = False,
    model: str | None = None,
    history: list[BaseMessage] | None = None,
    conversation_id: str | None = None,
) -> dict:
    """Async path using ``agent.ainvoke`` (Phase 3C) with optional multi-turn history.

    Sync SQL/RAG tool bodies still run on the event-loop thread (same-session
    safe; brief blocking I/O). Retries use ``asyncio.sleep``. Compatible with
    checkpoint recovery and Pydantic validation.
    """
    cfg = reliability_config_from_env()
    agent_model = _resolve_agent_model(model)
    cp = new_checkpoint()
    collector = TraceCollector()
    token = set_trace_collector(collector)
    retries_used = 0
    invoke_messages = _build_invoke_messages(question, history)

    try:
        input_decision = classify_input_risk(question)
        cp.touch(AgentStage.INPUT_CLASSIFIED)
        save_checkpoint(cp, persist=persist_checkpoint)

        if input_decision.use_emergency_path and input_decision.canned_response:
            return _emergency_payload(
                question=question,
                response=input_decision.canned_response,
                input_decision=input_decision,
                cp=cp,
                cfg=cfg,
                collector=collector,
                capture_trace=capture_trace,
                agent_model=agent_model,
                execution_mode="async",
                conversation_id=conversation_id,
            )

        tools = make_tools(
            db,
            participant_code,
            trace_collector=collector,
            block_tools=input_decision.block_tools,
        )
        llm = ChatGroq(
            groq_api_key=GROQ_API_KEY,
            model_name=agent_model,
            temperature=0,
            timeout=cfg.agent_timeout_s,
        )
        agent = create_agent(
            model=llm,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            debug=False,
        )
        top_k = rag_top_k()
        score_thr = rag_score_threshold()
        base_tags = list(ls_tags or [])
        base_meta = {
            **(ls_metadata or {}),
            "rag_top_k": top_k,
            "rag_score_threshold": score_thr,
            "agent_model": agent_model,
            "request_id": cp.request_id,
            "safety_risk": input_decision.risk.value,
            "phi_policy": "no_raw_hrv_numbers_in_trace_metadata",
            "execution_mode": "async",
            "multi_turn": bool(history),
            "history_message_count": len(history or []),
        }
        if conversation_id:
            base_meta["conversation_id"] = conversation_id

        async def _ainvoke_once() -> tuple[list, Any]:
            cp.touch(AgentStage.INVOKING)
            ls_cfg = agent_run_config(
                run_name=run_name,
                tags=base_tags
                + failure_diagnosis_tags(
                    stage=cp.stage.value,
                    safety_risk=input_decision.risk.value,
                    retried=retries_used > 0,
                ),
                metadata={
                    **base_meta,
                    **failure_diagnosis_metadata(
                        request_id=cp.request_id,
                        stage=cp.stage.value,
                        retry_count=retries_used,
                        safety_risk=input_decision.risk.value,
                    ),
                },
            )
            invoke_cfg = langgraph_run_config(
                recursion_limit=cfg.recursion_limit,
                base=ls_cfg,
            )
            result = await agent.ainvoke(
                {"messages": invoke_messages},
                config=invoke_cfg,
            )
            return result["messages"], result

        messages: list = []
        with LatencyTimer() as timer:
            try:

                def _on_retry(attempt: int, exc: BaseException, kind: ErrorKind) -> None:
                    nonlocal retries_used
                    retries_used = attempt
                    cp.retry_count = attempt
                    cp.error_kind = kind.value
                    cp.error_message = type(exc).__name__
                    _sync_checkpoint_from_collector(cp, collector)
                    save_checkpoint(cp, persist=persist_checkpoint)

                messages, _raw = await run_with_retries_async(
                    _ainvoke_once,
                    config=cfg,
                    on_retry=_on_retry,
                )
            except BaseException as exc:
                return _finalize_failure_payload(
                    question=question,
                    messages=messages,
                    collector=collector,
                    cp=cp,
                    input_decision=input_decision,
                    cfg=cfg,
                    retries_used=retries_used,
                    timer=timer,
                    agent_model=agent_model,
                    top_k=top_k,
                    capture_trace=capture_trace,
                    persist_checkpoint=persist_checkpoint,
                    execution_mode="async",
                    exc=exc,
                    conversation_id=conversation_id,
                )

            return _finalize_success_payload(
                question=question,
                messages=messages,
                collector=collector,
                cp=cp,
                input_decision=input_decision,
                cfg=cfg,
                retries_used=retries_used,
                timer=timer,
                agent_model=agent_model,
                top_k=top_k,
                capture_trace=capture_trace,
                persist_checkpoint=persist_checkpoint,
                execution_mode="async",
                conversation_id=conversation_id,
            )
    finally:
        reset_trace_collector(token)
