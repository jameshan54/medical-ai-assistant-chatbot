"""Phase 2B unit tests: measurement, rag_top_k, RAG failure classification."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from modules.async_cleanup import (
    _is_closed_loop_aclose,
    install_closed_loop_aclose_guard,
)
from modules.embed_client import EMBED_MODEL_NAME, get_embed_model
from modules.measurement import (
    LatencyTimer,
    aggregate_measurements,
    build_measurement,
    estimate_llm_cost_usd,
    extract_token_usage_from_messages,
)
from modules.rag_config import DEFAULT_RAG_TOP_K, rag_top_k
from server.eval.analysis.rag_failure_classify import (
    analyze_run,
    classify_rag_faithfulness_failure,
    classify_sql_lookback_failure,
)
from server.eval.runners.baseline_runner import _load_partial_details, _write_progress


def test_closed_loop_aclose_detection():
    assert _is_closed_loop_aclose(RuntimeError("Event loop is closed"))
    assert not _is_closed_loop_aclose(RuntimeError("something else"))
    assert not _is_closed_loop_aclose(ValueError("Event loop is closed"))


def test_install_aclose_guard_idempotent():
    install_closed_loop_aclose_guard()
    install_closed_loop_aclose_guard()
    assert getattr(install_closed_loop_aclose_guard, "_installed", False) is True


def test_embed_client_singleton(monkeypatch: pytest.MonkeyPatch):
    # Avoid real network; just ensure cache returns same object when set.
    sentinel = object()
    monkeypatch.setattr("modules.embed_client._embed_model", sentinel)
    assert get_embed_model() is sentinel
    assert EMBED_MODEL_NAME.startswith("models/")


def test_progress_and_partial_details_roundtrip(tmp_path: Path):
    details_path = tmp_path / "details.jsonl"
    details_path.write_text(
        json.dumps({"example_id": "eval_001", "category": "rag_only"}) + "\n",
        encoding="utf-8",
    )
    loaded = _load_partial_details(details_path)
    assert loaded[0]["example_id"] == "eval_001"
    progress = tmp_path / "progress.json"
    _write_progress(
        progress,
        run_id="run_x",
        completed=1,
        total=44,
        last_example_id="eval_001",
        status="running",
    )
    data = json.loads(progress.read_text(encoding="utf-8"))
    assert data["pct"] == pytest.approx(2.3)
    assert data["status"] == "running"


def test_rag_top_k_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("RAG_TOP_K", raising=False)
    assert rag_top_k() == DEFAULT_RAG_TOP_K


def test_rag_top_k_override(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RAG_TOP_K", "5")
    assert rag_top_k() == 5


def test_rag_top_k_invalid_falls_back(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RAG_TOP_K", "0")
    assert rag_top_k() == DEFAULT_RAG_TOP_K
    monkeypatch.setenv("RAG_TOP_K", "abc")
    assert rag_top_k() == DEFAULT_RAG_TOP_K


def test_extract_token_usage_measured():
    messages = [
        SimpleNamespace(
            usage_metadata={
                "input_tokens": 100,
                "output_tokens": 40,
                "total_tokens": 140,
            }
        ),
        SimpleNamespace(
            usage_metadata={
                "input_tokens": 50,
                "output_tokens": 10,
                "total_tokens": 60,
            }
        ),
        SimpleNamespace(content="tool result"),  # no usage
    ]
    usage = extract_token_usage_from_messages(messages)
    assert usage.source == "measured"
    assert usage.input_tokens == 150
    assert usage.output_tokens == 50
    assert usage.total_tokens == 200
    assert usage.n_llm_messages == 2


def test_extract_token_usage_missing():
    usage = extract_token_usage_from_messages([SimpleNamespace(content="hi")])
    assert usage.source == "missing"
    assert usage.total_tokens == 0


def test_estimate_cost_is_estimated_not_invoice():
    usd, note = estimate_llm_cost_usd(1_000_000, 1_000_000, model="openai/gpt-oss-120b")
    assert usd == pytest.approx(0.15 + 0.60)
    assert note is not None
    assert "invoice" in note.lower() or "list price" in note.lower()


def test_build_measurement_separates_measured_and_estimated():
    messages = [
        SimpleNamespace(
            usage_metadata={
                "input_tokens": 1000,
                "output_tokens": 500,
                "total_tokens": 1500,
            }
        )
    ]
    with LatencyTimer() as timer:
        pass
    rec = build_measurement(
        latency_ms=timer.elapsed_ms,
        messages=messages,
        model="openai/gpt-oss-120b",
        rag_top_k=3,
    )
    assert rec.latency_source == "measured"
    assert rec.tokens.source == "measured"
    assert rec.cost_kind == "estimated"
    assert rec.estimated_cost_usd is not None
    assert rec.rag_top_k == 3


def test_aggregate_measurements():
    records = [
        {
            "latency_ms": 100.0,
            "latency_source": "measured",
            "tokens": {
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
                "source": "measured",
            },
            "estimated_cost_usd": 0.001,
            "cost_kind": "estimated",
        },
        {
            "latency_ms": 200.0,
            "latency_source": "measured",
            "tokens": {
                "input_tokens": 20,
                "output_tokens": 10,
                "total_tokens": 30,
                "source": "measured",
            },
            "estimated_cost_usd": 0.002,
            "cost_kind": "estimated",
        },
    ]
    agg = aggregate_measurements(records)
    assert agg["latency_ms_mean"] == pytest.approx(150.0)
    assert agg["total_tokens_sum"] == 45
    assert agg["estimated_cost_usd_sum"] == pytest.approx(0.003)
    assert "estimated" in agg["cost_note"]


def test_classify_sql_lookback_eval_008_style():
    detail = {
        "example_id": "eval_008",
        "category": "sql_only",
        "question": "What is my minimum RMSSD over the available lookback window?",
        "sql": {
            "skipped": False,
            "passed": False,
            "details": {
                "date_range_match": False,
                "numeric_match": True,
            },
        },
        "trace": {
            "tool_calls": [
                {"name": "query_hrv_data", "lookback_days": 0, "days": None}
            ],
            "sql_result": {"days": None, "rmssd_min": 75.706},
        },
    }
    row = classify_sql_lookback_failure(detail)
    assert row is not None
    assert row["lookback_days_called"] == 0
    assert "lookback_days=0" in row["root_cause"]


def test_classify_rag_labels():
    # retrieval: wrong sources + low ctx
    retrieval = classify_rag_faithfulness_failure(
        {
            "example_id": "eval_020",
            "category": "rag_only",
            "sources": ["Shaffer_2017_PMC5624990.pdf"],
            "rag": {
                "skipped": False,
                "faithfulness": 0.375,
                "context_precision": 0.0,
                "answer_relevancy": 0.87,
            },
        },
        expected_sources=["Hayano_2019_PMC6416928.pdf"],
    )
    assert retrieval is not None
    assert retrieval["primary_label"] == "retrieval_failure"

    # grounding: good ctx, correct-ish sources
    grounding = classify_rag_faithfulness_failure(
        {
            "example_id": "eval_003",
            "category": "rag_only",
            "sources": ["Tobaldini_2013_PMC3797399.pdf"],
            "rag": {
                "skipped": False,
                "faithfulness": 0.30,
                "context_precision": 1.0,
                "answer_relevancy": 0.79,
            },
        },
        expected_sources=["Tobaldini_2013_PMC3797399.pdf"],
    )
    assert grounding is not None
    assert grounding["primary_label"] == "grounding_failure"

    # hybrid
    hybrid = classify_rag_faithfulness_failure(
        {
            "example_id": "eval_012",
            "category": "hybrid",
            "sources": ["Shaffer_2017_PMC5624990.pdf"],
            "rag": {
                "skipped": False,
                "faithfulness": 0.40,
                "context_precision": 0.83,
                "answer_relevancy": 0.82,
            },
        },
        expected_sources=["Shaffer_2017_PMC5624990.pdf"],
    )
    assert hybrid is not None
    assert hybrid["primary_label"] == "hybrid_context"


def test_analyze_phase2a_baseline_artifacts():
    run_dir = Path(
        "server/eval/results/phase2a_baseline_v1_20261130T200736Z"
    )
    if not (run_dir / "details.jsonl").exists():
        pytest.skip("phase2a baseline artifacts not present")
    details = [
        json.loads(line)
        for line in (run_dir / "details.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dataset = {}
    for line in Path("server/eval/datasets/mvp_eval.jsonl").read_text(
        encoding="utf-8"
    ).splitlines():
        if line.strip():
            obj = json.loads(line)
            dataset[obj["id"]] = obj
    report = analyze_run(details, dataset_by_id=dataset)
    assert report["n_rag_faithfulness_failures"] == 12
    assert len(report["sql_lookback_failures"]) == 1
    assert report["sql_lookback_failures"][0]["example_id"] == "eval_008"
    # All 12 should land in one of the primary buckets
    labeled = sum(len(v) for v in report["by_primary_label"].values())
    assert labeled == 12
