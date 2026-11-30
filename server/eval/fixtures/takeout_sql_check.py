"""Compare Takeout CSV aggregates with the production SQL query path.

Uses an in-memory SQLite database only. Does not open the project database
and does not send readings to an external service.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_SERVER_ROOT = Path(__file__).resolve().parents[2]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))

from models.hrv import HRVReading, Participant  # noqa: E402
from modules.csv_handlers import _to_float  # noqa: E402
from modules.db import Base  # noqa: E402
from modules.sql_handlers import build_sql_result  # noqa: E402
from server.eval.fixtures.takeout_normalize import normalize_takeout_source  # noqa: E402
from server.eval.ground_truth.compute_sql_truth import compute_sql_truth  # noqa: E402

TAKEOUT_PARTICIPANT = "TAKEOUT_LOCAL"
_WINDOWS = (("30", 30), ("60", 60), ("90", 90), ("all", None))


def assert_takeout_participant_code(participant_code: str) -> None:
    if not participant_code.startswith("TAKEOUT_"):
        raise ValueError(
            "refusing Takeout SQL check for "
            f"{participant_code!r}: use a TAKEOUT_* code, not an eval or production participant"
        )


def _close(actual: float | None, expected: float | None) -> bool:
    if actual is None or expected is None:
        return actual is None and expected is None
    return abs(actual - expected) <= 1e-6


def verify_normalized_csv_against_sql(
    csv_path: Path,
    *,
    reference_date: datetime,
    participant_code: str = TAKEOUT_PARTICIPANT,
) -> dict:
    """Load a normalized CSV into memory and compare SQL windows to independent truth."""
    assert_takeout_participant_code(participant_code)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    previous_reference = os.environ.get("EVAL_SQL_REFERENCE_DATE")
    try:
        participant = Participant(participant_code=participant_code)
        db.add(participant)
        db.flush()
        with csv_path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                db.add(
                    HRVReading(
                        participant_id=participant.id,
                        recorded_at=datetime.fromisoformat(row["timestamp"]),
                        rmssd=_to_float(row.get("rmssd")),
                        source="takeout_local_check",
                    )
                )
        db.commit()

        os.environ["EVAL_SQL_REFERENCE_DATE"] = reference_date.date().isoformat()
        windows: dict[str, dict] = {}
        for label, days in _WINDOWS:
            actual = build_sql_result(db, participant_code, days=days)
            truth = compute_sql_truth(
                csv_path,
                reference_date,
                days,
                participant_code,
            )
            windows[label] = {
                "reading_count": actual.get("reading_count"),
                "reading_count_match": actual.get("reading_count") == truth["reading_count"],
                "avg_match": _close(actual.get("rmssd_avg"), truth["rmssd_avg"]),
                "min_match": _close(actual.get("rmssd_min"), truth["rmssd_min"]),
                "max_match": _close(actual.get("rmssd_max"), truth["rmssd_max"]),
            }
        codes = [row.participant_code for row in db.query(Participant).all()]
        passed = all(
            item["reading_count_match"]
            and item["avg_match"]
            and item["min_match"]
            and item["max_match"]
            for item in windows.values()
        )
        return {
            "participant_code": participant_code,
            "participants_in_check_db": codes,
            "reference_date": reference_date.date().isoformat(),
            "windows": windows,
            "passed": passed,
            "database": "sqlite-memory",
        }
    finally:
        if previous_reference is None:
            os.environ.pop("EVAL_SQL_REFERENCE_DATE", None)
        else:
            os.environ["EVAL_SQL_REFERENCE_DATE"] = previous_reference
        db.close()
        engine.dispose()


def reference_date_from_normalized_csv(csv_path: Path) -> datetime:
    latest: datetime | None = None
    with csv_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ts = datetime.fromisoformat(row["timestamp"])
            if latest is None or ts > latest:
                latest = ts
    if latest is None:
        raise ValueError(f"{csv_path} has no rows")
    return datetime(latest.year, latest.month, latest.day)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Normalize local Takeout CSVs and check SQL windows in memory"
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path("data/processed/takeout_hrv_normalized.csv"),
    )
    args = parser.parse_args(argv)
    try:
        summary = normalize_takeout_source(args.source, args.dest)
        reference = reference_date_from_normalized_csv(args.dest)
        check = verify_normalized_csv_against_sql(args.dest, reference_date=reference)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"normalization": summary, "sql_check": check}, indent=2))
    return 0 if check["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
