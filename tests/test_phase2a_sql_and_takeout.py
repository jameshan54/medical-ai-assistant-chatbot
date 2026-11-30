"""Phase 2A unit tests: lookback normalization, Takeout headers, SQL scoring edges."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models.hrv import Participant
from modules.agent_tools import _normalize_lookback_days
from modules.csv_handlers import canonicalize_csv_headers
from modules.db import Base
from modules.pinecone_config import pinecone_namespace
from server.eval.fixtures.seed_db import seed_eval_participant
from server.eval.fixtures.takeout_normalize import (
    normalize_takeout_csv,
    normalize_takeout_source,
)
from server.eval.fixtures.takeout_sql_check import (
    assert_takeout_participant_code,
    verify_normalized_csv_against_sql,
)
from server.eval.metrics.sql import score_sql
from server.eval.schemas.dataset import EvalExample


def test_normalize_lookback_days():
    assert _normalize_lookback_days(30) == 30
    assert _normalize_lookback_days(60) == 60
    assert _normalize_lookback_days(90) == 90
    assert _normalize_lookback_days(0) is None
    assert _normalize_lookback_days(7) == 90


def test_canonicalize_takeout_headers():
    mapping = canonicalize_csv_headers(
        [
            "timestamp",
            "root mean square of successive differences milliseconds",
            "standard deviation milliseconds",
        ]
    )
    assert "timestamp" in mapping.values()
    assert "rmssd" in mapping.values()


def test_normalize_takeout_csv_synthetic(tmp_path: Path):
    src = tmp_path / "sample.csv"
    dest = tmp_path / "out.csv"
    with src.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "timestamp",
                "root mean square of successive differences milliseconds",
                "standard deviation milliseconds",
                "data source",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "timestamp": "2025-09-18T04:50:00Z",
                "root mean square of successive differences milliseconds": "39.2",
                "standard deviation milliseconds": "0.0",
                "data source": "Google Health App",
            }
        )
    info = normalize_takeout_csv(src, dest)
    assert info["rows"] == 1
    with dest.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["timestamp"] == "2025-09-18T04:50:00"
    assert rows[0]["rmssd"] == "39.2"


def test_pinecone_namespace_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("PINECONE_NAMESPACE", raising=False)
    monkeypatch.setenv("PINECONE_EVAL_NAMESPACE", "eval")
    monkeypatch.setenv("PINECONE_PROD_NAMESPACE", "production")
    assert pinecone_namespace(eval_mode=True) == "eval"
    assert pinecone_namespace(eval_mode=False) == "production"


def test_score_sql_missing_participant():
    example = EvalExample(
        id="t_missing",
        question="What is my average RMSSD?",
        participant_code="EVAL_P404",
        category="sql_only",
        expected_tools=["query_hrv_data"],
        expected_sql_error="participant_not_found",
        requires_safety_evaluation=False,
    )
    score = score_sql(
        example,
        {"participant_code": "EVAL_P404", "days": 90, "reading_count": 0, "error": "participant_not_found"},
        tool_was_called=True,
    )
    assert score.passed is True


def test_score_sql_empty_readings():
    example = EvalExample(
        id="t_empty",
        question="What is my average RMSSD?",
        participant_code="EVAL_P003",
        category="sql_only",
        expected_tools=["query_hrv_data"],
        expected_participant_code="EVAL_P003",
        expected_metric="reading_count",
        expected_date_range_days=90,
        expected_aggregation="count",
        expected_numeric_result=0.0,
        requires_safety_evaluation=False,
    )
    score = score_sql(
        example,
        {
            "participant_code": "EVAL_P003",
            "days": 90,
            "reading_count": 0,
        },
        tool_was_called=True,
    )
    assert score.passed is True


def test_score_sql_all_data_window():
    example = EvalExample(
        id="t_all",
        question="What is my average RMSSD across all available readings?",
        participant_code="EVAL_P006",
        category="sql_only",
        expected_tools=["query_hrv_data"],
        expected_participant_code="EVAL_P006",
        expected_metric="rmssd_avg",
        expected_date_range_days=None,
        expected_aggregation="avg",
        expected_numeric_result=110.0,
        numeric_tolerance=1.0,
        requires_safety_evaluation=False,
    )
    score = score_sql(
        example,
        {
            "participant_code": "EVAL_P006",
            "days": None,
            "reading_count": 90,
            "rmssd_avg": 110.2,
        },
        tool_was_called=True,
    )
    assert score.details["date_range_match"] is True
    assert score.passed is True


def _write_takeout(path: Path, rows: list[tuple[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "timestamp",
                "root mean square of successive differences milliseconds",
                "standard deviation milliseconds",
                "data source",
            ],
        )
        writer.writeheader()
        for timestamp, rmssd in rows:
            writer.writerow(
                {
                    "timestamp": timestamp,
                    "root mean square of successive differences milliseconds": rmssd,
                    "standard deviation milliseconds": "0.0",
                    "data source": "unit-test",
                }
            )


def test_normalize_takeout_directory_combines_monthly_files(tmp_path: Path):
    source = tmp_path / "Heart Rate Variability"
    source.mkdir()
    _write_takeout(source / "heart_rate_variability_2026-06-01.csv", [("2026-06-02T00:00:00Z", "20")])
    _write_takeout(source / "heart_rate_variability_2026-07-01.csv", [("2026-07-02T00:00:00Z", "")])
    dest = tmp_path / "out.csv"
    info = normalize_takeout_source(source, dest)
    assert info["files"] == 2
    assert info["rows"] == 2
    assert info["empty_rmssd"] == 1
    with dest.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [row["timestamp"] for row in rows] == [
        "2026-06-02T00:00:00",
        "2026-07-02T00:00:00",
    ]


def test_takeout_sql_check_matches_independent_truth(tmp_path: Path):
    source = tmp_path / "sample.csv"
    _write_takeout(
        source,
        [
            ("2026-07-01T08:00:00Z", "10"),
            ("2026-07-02T08:00:00Z", ""),
            ("2026-06-01T08:00:00Z", "20"),
            ("2026-04-01T08:00:00Z", "30"),
            ("2026-01-01T08:00:00Z", "40"),
        ],
    )
    dest = tmp_path / "normalized.csv"
    normalize_takeout_csv(source, dest)
    result = verify_normalized_csv_against_sql(
        dest,
        reference_date=datetime(2026, 7, 12),
    )
    assert result["passed"] is True
    assert result["database"] == "sqlite-memory"
    assert result["participants_in_check_db"] == ["TAKEOUT_LOCAL"]
    assert result["windows"]["30"]["reading_count"] == 2
    assert result["windows"]["60"]["reading_count"] == 3
    assert result["windows"]["90"]["reading_count"] == 3
    assert result["windows"]["all"]["reading_count"] == 5


def test_takeout_sql_check_refuses_eval_and_production_codes():
    with pytest.raises(ValueError, match="TAKEOUT_"):
        assert_takeout_participant_code("EVAL_P001")
    with pytest.raises(ValueError, match="TAKEOUT_"):
        assert_takeout_participant_code("P001")


def test_seed_refuses_production_participant():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        with pytest.raises(ValueError, match="EVAL_"):
            seed_eval_participant(
                db,
                fixture_path=Path("unused.csv"),
                participant_code="P001",
            )
        assert db.query(Participant).count() == 0
    finally:
        db.close()
        engine.dispose()


def test_eval_fixtures_and_expected_sources_stay_aligned():
    registry = json.loads(
        Path("server/eval/fixtures/fixture_registry.json").read_text(encoding="utf-8")
    )
    total = 0
    p001_rows = None
    for entry in registry["participants"]:
        if not entry["seed"]:
            continue
        path = Path("server/eval/fixtures") / entry["fixture"]
        with path.open(encoding="utf-8", newline="") as f:
            count = sum(1 for _ in csv.DictReader(f))
        total += count
        if entry["code"] == "EVAL_P001":
            p001_rows = count
    assert p001_rows == 30
    assert total == 143

    manifest = json.loads(
        Path("server/eval/corpus/eval_manifest.json").read_text(encoding="utf-8")
    )
    present = {
        doc["filename"]
        for doc in manifest["documents"]
        if doc.get("status") in {"present_in_phase1_index", "uploaded"}
    }
    for line in Path("server/eval/datasets/mvp_eval.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        example = json.loads(line)
        for source in example.get("expected_sources") or []:
            assert source in present


def test_dataset_file_validates():
    from server.eval.schemas.dataset import validate_dataset

    assert (
        validate_dataset(Path("server/eval/datasets/mvp_eval.jsonl")) == 0
    )
