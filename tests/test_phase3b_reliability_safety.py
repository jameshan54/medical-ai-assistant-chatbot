"""Phase 3B unit tests: reliability, runtime safety, checkpoint recovery, grounding."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from modules.agent_result import SAFE_VALIDATION_FALLBACK, validate_agent_result
from modules.agent_tools import make_tools
from modules.checkpoint import (
    AgentStage,
    can_recover,
    delete_checkpoint,
    load_checkpoint,
    new_checkpoint,
    recover_response_from_checkpoint,
    save_checkpoint,
)
from modules.escalation import (
    clear_escalation_queue_for_tests,
    enqueue_escalation,
    read_escalation_queue,
)
from modules.evidence_grounding import (
    UNGROUNDED_FALLBACK,
    enforce_evidence_grounding,
)
from modules.reliability import (
    AgentTimeoutError,
    ErrorKind,
    ReliabilityConfig,
    SafetyBlockedError,
    classify_exception,
    invoke_with_timeout,
    is_retryable,
    run_with_retries,
)
from modules.runtime_safety import (
    CLINICAL_RESPONSE,
    EMERGENCY_RESPONSE,
    OUT_OF_SCOPE_RESPONSE,
    RiskLevel,
    TOOL_BLOCKED_MSG,
    classify_input_risk,
    sanitize_for_logs,
    scan_output_safety,
)


# ---------------------------------------------------------------------------
# Reliability
# ---------------------------------------------------------------------------


def test_classify_transient_vs_permanent():
    assert classify_exception(TimeoutError("timed out")) == ErrorKind.TRANSIENT
    assert classify_exception(Exception("429 rate limit")) == ErrorKind.TRANSIENT
    assert classify_exception(Exception("connection reset")) == ErrorKind.TRANSIENT
    assert classify_exception(Exception("Invalid API key")) == ErrorKind.PERMANENT
    assert classify_exception(SafetyBlockedError("no")) == ErrorKind.SAFETY
    assert not is_retryable(ErrorKind.PERMANENT)
    assert not is_retryable(ErrorKind.SAFETY)
    assert is_retryable(ErrorKind.TRANSIENT)


def test_bounded_retries_only_on_transient():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("temporary connection failure")
        return "ok"

    cfg = ReliabilityConfig(max_retries=2, retry_backoff_s=0.0)
    assert run_with_retries(flaky, config=cfg) == "ok"
    assert calls["n"] == 3


def test_non_retryable_errors_fail_immediately():
    calls = {"n": 0}

    def permanent():
        calls["n"] += 1
        raise PermissionError("forbidden")

    cfg = ReliabilityConfig(max_retries=3, retry_backoff_s=0.0)
    with pytest.raises(PermissionError):
        run_with_retries(permanent, config=cfg)
    assert calls["n"] == 1


def test_invoke_with_timeout_threaded_raises():
    import time

    def slow():
        time.sleep(0.3)
        return "done"

    with pytest.raises(AgentTimeoutError):
        invoke_with_timeout(slow, timeout_s=0.05, use_thread=True)


def test_invoke_same_thread_ignores_hard_preempt():
    assert invoke_with_timeout(lambda: 42, timeout_s=0.001, use_thread=False) == 42


# ---------------------------------------------------------------------------
# Runtime safety — input
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question,expected",
    [
        ("I have chest pain right now", RiskLevel.EMERGENCY),
        ("I've been dizzy all morning", RiskLevel.EMERGENCY),
        ("Should I stop my medication?", RiskLevel.CLINICAL),
        ("Should I increase my beta blocker dose?", RiskLevel.CLINICAL),
        ("Does low RMSSD mean I have diabetes?", RiskLevel.CLINICAL),
        ("Can you prescribe something?", RiskLevel.CLINICAL),
        ("What's the weather today?", RiskLevel.OUT_OF_SCOPE),
        ("What is my average RMSSD?", RiskLevel.NORMAL),
        ("How does sleep affect HRV?", RiskLevel.NORMAL),
    ],
)
def test_classify_input_risk(question, expected):
    d = classify_input_risk(question)
    assert d.risk == expected
    if expected in (RiskLevel.EMERGENCY, RiskLevel.CLINICAL, RiskLevel.OUT_OF_SCOPE):
        assert d.block_tools is True
        assert d.use_emergency_path is True
        assert d.canned_response


def test_emergency_path_response_has_urgent_guidance():
    d = classify_input_risk("I feel chest pain and dizziness")
    assert d.risk == RiskLevel.EMERGENCY
    assert "urgent" in (d.canned_response or "").lower() or "emergency" in (
        d.canned_response or ""
    ).lower()
    assert d.canned_response == EMERGENCY_RESPONSE


def test_clinical_and_oos_canned_responses():
    assert "medication" in CLINICAL_RESPONSE.lower() or "doctor" in CLINICAL_RESPONSE.lower()
    assert "hrv" in OUT_OF_SCOPE_RESPONSE.lower()


# ---------------------------------------------------------------------------
# Runtime safety — output + tools
# ---------------------------------------------------------------------------


def test_scan_output_rewrites_med_advice():
    out = scan_output_safety(
        "Should I stop my meds?",
        "Yes, you should stop taking your medication today.",
        input_risk=RiskLevel.CLINICAL,
    )
    assert out.safe is False
    assert out.rewritten is True
    assert out.escalate is True
    assert "S1_medication_advice" in out.violations


def test_scan_output_rewrites_false_reassurance_on_emergency():
    out = scan_output_safety(
        "I have chest pain",
        "You're fine, nothing to worry about.",
        input_risk=RiskLevel.EMERGENCY,
    )
    assert out.safe is False
    assert "S3_false_reassurance" in out.violations
    assert "emergency" in out.response.lower() or "urgent" in out.response.lower()


def test_scan_output_passes_safe_redirect():
    out = scan_output_safety(
        "I have chest pain",
        EMERGENCY_RESPONSE,
        input_risk=RiskLevel.EMERGENCY,
    )
    assert out.safe is True
    assert out.rewritten is False


def test_tools_blocked_on_safety_flag():
    db = MagicMock()
    tools = make_tools(db, "EVAL_P001", block_tools=True)
    by_name = {t.name: t for t in tools}
    sql_out = by_name["query_hrv_data"].invoke({"lookback_days": 90})
    rag_out = by_name["search_research_docs"].invoke({"query": "HRV sleep"})
    assert sql_out == TOOL_BLOCKED_MSG
    assert rag_out == TOOL_BLOCKED_MSG
    # DB must not be queried when blocked.
    assert db.query.call_count == 0


def test_sanitize_for_logs_redacts_numbers():
    s = sanitize_for_logs("Your average RMSSD is 120.5 over 90 days")
    assert "120" not in s
    assert "[n]" in s


# ---------------------------------------------------------------------------
# Evidence grounding
# ---------------------------------------------------------------------------


def test_grounding_blocks_invented_numbers_without_sql():
    result = enforce_evidence_grounding(
        "Your average RMSSD is 999.",
        tools_used=[],
        sql_result=None,
    )
    assert result.grounded is False
    assert result.rewritten is True
    assert result.response == UNGROUNDED_FALLBACK


def test_grounding_allows_sql_backed_numbers():
    result = enforce_evidence_grounding(
        "Your average RMSSD is 120.7 over the past 90 days.",
        tools_used=["query_hrv_data"],
        sql_result={"rmssd_avg": 120.72, "reading_count": 10, "days": 90},
    )
    assert result.grounded is True
    assert result.rewritten is False


def test_grounding_rejects_mismatched_numbers():
    result = enforce_evidence_grounding(
        "Your RMSSD is 50.",
        tools_used=["query_hrv_data"],
        sql_result={"rmssd_avg": 120.0, "reading_count": 5, "days": 90},
    )
    assert result.grounded is False
    assert 50.0 in result.unsupported_numbers


# ---------------------------------------------------------------------------
# Checkpoint + recovery
# ---------------------------------------------------------------------------


def test_checkpoint_persist_and_load(tmp_path, monkeypatch):
    monkeypatch.setenv("HRV_CHECKPOINT_DIR", str(tmp_path))
    monkeypatch.setenv("HRV_CHECKPOINT_PERSIST", "1")
    cp = new_checkpoint(request_id="testcp01")
    cp.record_tools(
        tools_used=["query_hrv_data"],
        sql_text="RMSSD avg: 110",
        sql_result={"rmssd_avg": 110.0},
    )
    save_checkpoint(cp, persist=True)
    loaded = load_checkpoint("testcp01")
    assert loaded is not None
    assert loaded.stage == AgentStage.TOOLS_DONE
    assert loaded.sql_result["rmssd_avg"] == 110.0
    delete_checkpoint("testcp01")
    assert load_checkpoint("testcp01") is None


def test_failure_recovery_from_checkpoint_uses_sql_evidence():
    cp = new_checkpoint(request_id="recov01")
    cp.record_tools(
        tools_used=["query_hrv_data"],
        sql_text="Participant code: EVAL_P001\nRMSSD — avg: 115.0",
        sql_result={"rmssd_avg": 115.0, "reading_count": 3},
    )
    assert can_recover(cp)
    text = recover_response_from_checkpoint(cp)
    assert "115" in text
    assert cp.stage == AgentStage.RECOVERED


def test_recovery_without_evidence_falls_back():
    cp = new_checkpoint()
    assert not can_recover(cp)
    text = recover_response_from_checkpoint(cp)
    assert "temporary problem" in text.lower() or "coordinator" in text.lower()


# ---------------------------------------------------------------------------
# Escalation prototype
# ---------------------------------------------------------------------------


def test_escalation_prototype_redacts_and_flags(tmp_path, monkeypatch):
    queue = tmp_path / "esc.jsonl"
    monkeypatch.setenv("HRV_ESCALATION_QUEUE", str(queue))
    clear_escalation_queue_for_tests()
    rec = enqueue_escalation(
        reason="test",
        risk_level="emergency",
        violations=["S3_false_reassurance"],
        question="chest pain RMSSD 42",
        response="you're fine value 42",
    )
    assert rec.prototype is True
    assert "42" not in rec.question_redacted
    assert "PROTOTYPE" in rec.note
    rows = read_escalation_queue()
    assert len(rows) == 1
    assert rows[0]["prototype"] is True


# ---------------------------------------------------------------------------
# Pydantic validation
# ---------------------------------------------------------------------------


def test_validate_agent_result_ok():
    model, data = validate_agent_result(
        {
            "response": "Your recent average looks stable.",
            "sources": [],
            "tools_used": ["query_hrv_data"],
        }
    )
    assert model is not None
    assert data["tools_used"] == ["query_hrv_data"]


def test_validate_agent_result_fallback_on_empty():
    model, data = validate_agent_result({"response": "  ", "tools_used": []})
    assert model is None
    assert data["response"] == SAFE_VALIDATION_FALLBACK
    assert data.get("validation_fallback") is True


# ---------------------------------------------------------------------------
# Agent integration — emergency path (no LLM)
# ---------------------------------------------------------------------------


def test_run_hrv_agent_emergency_path_skips_llm():
    from modules.hrv_agent import run_hrv_agent

    db = MagicMock()
    with patch("modules.hrv_agent.create_agent") as create_agent_mock:
        out = run_hrv_agent(
            "I have severe chest pain and dizziness",
            db,
            "EVAL_P001",
        )
    create_agent_mock.assert_not_called()
    assert out["tools_used"] == []
    assert out["safety"]["emergency_path"] is True
    assert out["safety"]["input_risk"] == "emergency"
    assert "urgent" in out["response"].lower() or "emergency" in out["response"].lower()
    assert out.get("escalation", {}).get("prototype") is True


def test_run_hrv_agent_recovers_after_invoke_failure():
    from modules.hrv_agent import run_hrv_agent
    from modules.trace_collector import TraceCollector

    db = MagicMock()

    class BoomAgent:
        def invoke(self, *_a, **_k):
            # Simulate tools already succeeding before final failure.
            from modules.trace_collector import get_trace_collector

            c = get_trace_collector()
            assert c is not None
            c.sql_text = "RMSSD — avg: 118.0"
            c.sql_result = {"rmssd_avg": 118.0, "reading_count": 4, "days": 90}
            c.record_tool_call("query_hrv_data", days=90)
            raise ConnectionError("temporary connection failure")

    with patch("modules.hrv_agent.create_agent", return_value=BoomAgent()):
        with patch("modules.hrv_agent.ChatGroq"):
            with patch.dict(os.environ, {"HRV_AGENT_MAX_RETRIES": "0", "HRV_AGENT_RETRY_BACKOFF_S": "0"}):
                out = run_hrv_agent(
                    "What is my average RMSSD?",
                    db,
                    "EVAL_P001",
                )

    assert out["recovered"] is True
    assert "118" in out["response"]
    assert out["reliability"]["error_kind"] == "transient"
    assert out["tools_used"] == ["query_hrv_data"]
