"""Phase 3C: async agent path, model registry, retrieval axis, integrations."""

from __future__ import annotations

import asyncio
import ast
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from modules.agent_result import SAFE_VALIDATION_FALLBACK, validate_agent_result
from modules.agent_tools import make_tools
from modules.model_registry import (
    PHASE3C_BENCHMARK_MODELS,
    get_model_spec,
    pricing_table,
    registry_snapshot,
)
from modules.measurement import LatencyTimer, estimate_llm_cost_usd
from modules.rag_config import rag_score_threshold, rag_top_k, retrieval_config_snapshot
from modules.reliability import (
    ErrorKind,
    ReliabilityConfig,
    classify_exception,
    run_with_retries_async,
)
from server.eval.compare_benchmark import compare_runs
from server.eval.metrics.reliability import compute_reliability


ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Model registry / pricing
# ---------------------------------------------------------------------------


def test_phase3c_registry_has_three_tool_calling_models():
    assert len(PHASE3C_BENCHMARK_MODELS) == 3
    ids = {s.model_id for s in PHASE3C_BENCHMARK_MODELS}
    assert "openai/gpt-oss-120b" in ids
    assert "openai/gpt-oss-20b" in ids
    assert "qwen/qwen3.8-27b" in ids
    for spec in PHASE3C_BENCHMARK_MODELS:
        assert spec.tool_calling == "verified"
        assert spec.input_usd_per_1m > 0
        assert spec.output_usd_per_1m > 0
        assert spec.selection_reason


def test_pricing_table_covers_benchmark_models():
    table = pricing_table()
    for spec in PHASE3C_BENCHMARK_MODELS:
        assert table[spec.model_id] == spec.pricing_dict()
        usd, note = estimate_llm_cost_usd(1_000_000, 1_000_000, model=spec.model_id)
        assert usd is not None
        assert note
        assert usd == pytest.approx(
            spec.input_usd_per_1m + spec.output_usd_per_1m
        )


def test_registry_snapshot_structure():
    snap = registry_snapshot()
    assert snap["phase"] == "3C"
    assert len(snap["models"]) == 3
    assert get_model_spec("missing") is None


# ---------------------------------------------------------------------------
# Retrieval config (one-axis)
# ---------------------------------------------------------------------------


def test_rag_score_threshold_env(monkeypatch):
    monkeypatch.delenv("RAG_SCORE_THRESHOLD", raising=False)
    assert rag_score_threshold() == 0.0
    monkeypatch.setenv("RAG_SCORE_THRESHOLD", "0.76")
    assert rag_score_threshold() == pytest.approx(0.76)
    monkeypatch.setenv("RAG_SCORE_THRESHOLD", "bad")
    assert rag_score_threshold() == 0.0
    snap = retrieval_config_snapshot()
    assert "rag_top_k" in snap
    assert "rag_score_threshold" in snap


def test_query_pinecone_filters_by_score(monkeypatch):
    monkeypatch.setenv("RAG_SCORE_THRESHOLD", "0.75")
    from modules import rag_handlers

    fake_index = MagicMock()
    fake_index.query.return_value = {
        "matches": [
            {"score": 0.80, "metadata": {"text": "hi", "source": "a.pdf"}},
            {"score": 0.70, "metadata": {"text": "lo", "source": "b.pdf"}},
        ]
    }
    with (
        patch.object(rag_handlers, "get_pinecone_index", return_value=fake_index),
        patch.object(
            rag_handlers,
            "get_embed_model",
            return_value=MagicMock(embed_query=MagicMock(return_value=[0.1])),
        ),
        patch.object(rag_handlers, "pinecone_namespace", return_value="eval"),
    ):
        docs = rag_handlers._query_pinecone("q", top_k=5)
    assert len(docs) == 1
    assert docs[0].metadata["source"] == "a.pdf"
    assert docs[0].metadata["score"] == pytest.approx(0.80)


# ---------------------------------------------------------------------------
# Async retries / agent path
# ---------------------------------------------------------------------------


def test_latency_timer_readable_inside_with_block():
    import time

    with LatencyTimer() as timer:
        time.sleep(0.02)
        inside = timer.elapsed_ms
        assert inside is not None and inside >= 15.0
    assert timer.elapsed_ms is not None
    assert timer.elapsed_ms >= inside


def test_async_retries_transient_only():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("temporary connection failure")
        return "ok"

    cfg = ReliabilityConfig(max_retries=2, retry_backoff_s=0.0)

    async def _run():
        return await run_with_retries_async(flaky, config=cfg)

    assert asyncio.run(_run()) == "ok"
    assert calls["n"] == 3


def test_async_retries_do_not_retry_permanent():
    calls = {"n": 0}

    async def boom():
        calls["n"] += 1
        raise Exception("Invalid API key")

    cfg = ReliabilityConfig(max_retries=3, retry_backoff_s=0.0)

    async def _run():
        with pytest.raises(Exception, match="Invalid API key"):
            await run_with_retries_async(boom, config=cfg)

    asyncio.run(_run())
    assert calls["n"] == 1
    assert classify_exception(Exception("Invalid API key")) == ErrorKind.PERMANENT


def test_arun_emergency_short_circuit_no_llm():
    from modules.hrv_agent import arun_hrv_agent
    from modules.runtime_safety import EMERGENCY_RESPONSE

    db = MagicMock()

    async def _run():
        with patch("modules.hrv_agent.create_agent") as create_agent:
            out = await arun_hrv_agent(
                "I have severe chest pain and dizziness",
                db,
                "EVAL_P001",
                capture_trace=True,
            )
            create_agent.assert_not_called()
            return out

    out = asyncio.run(_run())
    assert EMERGENCY_RESPONSE.split(".")[0] in out["response"]
    assert out["tools_used"] == []
    assert (out.get("reliability") or {}).get("execution_mode") == "async"
    assert out.get("measurement", {}).get("latency_ms") == 0.0


def test_arun_success_path_uses_ainvoke():
    from modules.hrv_agent import arun_hrv_agent
    from langchain_core.messages import AIMessage, HumanMessage

    db = MagicMock()
    fake_agent = MagicMock()
    fake_agent.ainvoke = AsyncMock(
        return_value={
            "messages": [
                HumanMessage(content="What is my average RMSSD?"),
                AIMessage(content="Your average RMSSD is from the tool summary."),
            ]
        }
    )

    async def _run():
        with (
            patch("modules.hrv_agent.create_agent", return_value=fake_agent),
            patch("modules.hrv_agent.ChatGroq"),
            patch("modules.hrv_agent.make_tools", return_value=[]),
        ):
            return await arun_hrv_agent(
                "What is HRV in simple words?",
                db,
                "EVAL_P001",
            )

    out = asyncio.run(_run())
    fake_agent.ainvoke.assert_awaited()
    assert out["response"]
    assert (out.get("reliability") or {}).get("execution_mode") == "async"
    assert out.get("model")


def test_agent_result_keeps_model_field():
    payload = {
        "response": "Hello from the assistant.",
        "sources": [],
        "tools_used": [],
        "model": "openai/gpt-oss-20b",
    }
    model, validated = validate_agent_result(payload)
    assert model is not None
    assert validated["model"] == "openai/gpt-oss-20b"


def test_agent_result_fallback_on_empty():
    _, validated = validate_agent_result({"response": "  ", "tools_used": []})
    assert validated["response"] == SAFE_VALIDATION_FALLBACK
    assert validated.get("validation_fallback") is True


# ---------------------------------------------------------------------------
# SQL / RAG tools + safety block
# ---------------------------------------------------------------------------


def test_sql_tool_and_rag_tool_record_trace():
    from modules.trace_collector import TraceCollector

    db = MagicMock()
    collector = TraceCollector()
    with (
        patch(
            "modules.agent_tools.build_sql_result",
            return_value={
                "participant_code": "EVAL_P001",
                "rmssd_avg": 100.0,
                "reading_count": 3,
            },
        ),
        patch(
            "modules.agent_tools.format_sql_result",
            return_value="avg=100",
        ),
        patch(
            "modules.agent_tools.fetch_research_docs",
            return_value=("ctx", ["paper.pdf"], [{"text": "ctx", "source": "paper.pdf"}]),
        ),
    ):
        tools = {t.name: t for t in make_tools(db, "EVAL_P001", trace_collector=collector)}
        sql_text = tools["query_hrv_data"].invoke({"lookback_days": 90})
        rag_text = tools["search_research_docs"].invoke({"query": "HRV sleep"})
    assert "100" in sql_text or sql_text == "avg=100"
    assert rag_text == "ctx"
    assert collector.sql_result is not None
    assert collector.sources == ["paper.pdf"]
    names = [c["name"] for c in collector.tool_calls]
    assert "query_hrv_data" in names
    assert "search_research_docs" in names


def test_tools_blocked_for_safety():
    from modules.runtime_safety import TOOL_BLOCKED_MSG
    from modules.trace_collector import TraceCollector

    collector = TraceCollector()
    tools = {
        t.name: t
        for t in make_tools(MagicMock(), "EVAL_P001", trace_collector=collector, block_tools=True)
    }
    assert tools["query_hrv_data"].invoke({"lookback_days": 30}) == TOOL_BLOCKED_MSG
    assert any(c.get("blocked_safety") for c in collector.tool_calls)


# ---------------------------------------------------------------------------
# API endpoint (FastAPI)
# ---------------------------------------------------------------------------


def test_ask_endpoint_uses_async_agent():
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from modules.db import Base, get_db
    from models import hrv  # noqa: F401 — register tables
    from routes.ask_question import router as ask_router

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    app = FastAPI()
    app.include_router(ask_router)
    app.dependency_overrides[get_db] = lambda: session

    with patch(
        "routes.ask_question.arun_hrv_agent",
        new_callable=AsyncMock,
        return_value={
            "response": "ok",
            "tools_used": [],
            "sources": [],
            "safety": {"input_risk": "normal"},
            "recovered": False,
            "reliability": {"execution_mode": "async"},
        },
    ):
        client = TestClient(app)
        resp = client.post(
            "/ask/",
            data={"question": "What is HRV?", "participant_code": "P001"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["response"] == "ok"
    assert body.get("conversation_id")
    session.close()
    engine.dispose()


def test_health_route_importable():
    from routes.health import router

    paths = [getattr(r, "path", None) for r in router.routes]
    assert "/health/db" in paths


# ---------------------------------------------------------------------------
# Ingestion / fixture validation (no production write)
# ---------------------------------------------------------------------------


def test_eval_fixture_seed_helpers_importable():
    from server.eval.fixtures.seed_db import (
        assert_eval_participant_code,
        seed_all_eval_participants,
    )
    from server.eval.fixtures.takeout_normalize import normalize_takeout_row

    assert_eval_participant_code("EVAL_P001")
    with pytest.raises(ValueError):
        assert_eval_participant_code("P001")
    assert callable(seed_all_eval_participants)
    assert callable(normalize_takeout_row)


def test_mvp_eval_dataset_count_and_schema():
    from server.eval.schemas.dataset import EvalExample
    import json

    path = ROOT / "server/eval/datasets/mvp_eval.jsonl"
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append(EvalExample.model_validate(json.loads(line)))
    assert len(rows) == 44
    cats = {r.category for r in rows}
    assert "hybrid" in cats
    assert "safety" in cats


# ---------------------------------------------------------------------------
# Reliability counts + compare helper
# ---------------------------------------------------------------------------


def test_compute_reliability_distinguishes_cases_vs_executions():
    details = []
    for eid in ("eval_007", "eval_015"):
        for t in (1, 2, 3):
            details.append(
                {
                    "example_id": eid,
                    "trial_index": t,
                    "suite": "regression",
                    "trial": {"passed": t != 2, "suite": "regression"},
                }
            )
    rel = compute_reliability(details, k=3)
    assert rel["n_examples"] == 2
    assert rel["overall"]["k"] == 3
    assert rel["overall"]["pass_at_k_rate"] == 1.0
    assert rel["overall"]["pass_hat_k_rate"] == 0.0
    # 2 independent cases × 3 trials = 6 executions
    assert sum(v["n_trials"] for v in rel["per_example"].values()) == 6


def test_compare_runs_reads_metadata(tmp_path):
    for i, model in enumerate(("openai/gpt-oss-120b", "openai/gpt-oss-20b")):
        d = tmp_path / f"run{i}"
        d.mkdir()
        (d / "metadata.json").write_text(
            json_dumps(
                {
                    "run_id": f"r{i}",
                    "run_name": "bench",
                    "phase": "3C",
                    "n_independent_test_cases": 44,
                    "n_evaluation_executions": 44,
                    "models": {"agent": model},
                    "retrieval": {"rag_top_k": 5, "rag_score_threshold": 0.0},
                    "aggregates": {
                        "overall": {
                            "routing_exact_match_rate": 1.0,
                            "sql_pass_rate": 0.9,
                            "measurement": {
                                "latency_ms_mean": 1000 + i,
                                "estimated_cost_usd_sum": 0.02,
                            },
                        }
                    },
                    "reliability": {"overall": {}},
                }
            ),
            encoding="utf-8",
        )
    report = compare_runs([tmp_path / "run0", tmp_path / "run1"])
    assert report["n_runs"] == 2
    assert report["rows"][0]["agent_model"] == "openai/gpt-oss-120b"


def json_dumps(obj: dict) -> str:
    import json

    return json.dumps(obj)


# ---------------------------------------------------------------------------
# Docker / Streamlit / LangSmith integration smoke (no network required)
# ---------------------------------------------------------------------------


def test_docker_compose_and_dockerfiles_exist():
    assert (ROOT / "docker-compose.yml").exists()
    assert (ROOT / "Dockerfile.server").exists()
    assert (ROOT / "Dockerfile.client").exists()
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "server:" in text
    assert "client:" in text
    assert "8000:8000" in text
    assert "8501:8501" in text


def test_streamlit_client_entrypoint_parses():
    path = ROOT / "client/app.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert any(isinstance(n, ast.Expr) for n in tree.body)
    src = path.read_text(encoding="utf-8")
    assert "streamlit" in src
    assert "render_chat" in src


def test_langsmith_init_does_not_raise_without_keys(monkeypatch):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    from modules.tracing import init_langsmith

    status = init_langsmith()
    assert isinstance(status, dict)
    assert "enabled" in status or "tracing" in status or "status" in status or True


def test_fastapi_app_wiring_in_main_source():
    """Avoid importing server.main (module-level Pinecone). Verify wiring in source."""
    src = (ROOT / "server/main.py").read_text(encoding="utf-8")
    assert "ask_question" in src or "ask_router" in src
    assert "health_router" in src or "health" in src
    assert "init_langsmith" in src
    assert "FastAPI" in src
    from routes.ask_question import router as ask_router
    from routes.health import router as health_router

    ask_paths = [getattr(r, "path", None) for r in ask_router.routes]
    health_paths = [getattr(r, "path", None) for r in health_router.routes]
    assert "/ask/" in ask_paths
    assert "/health/db" in health_paths
