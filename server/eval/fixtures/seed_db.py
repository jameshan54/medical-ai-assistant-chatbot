"""Idempotent eval DB seed from fixture_registry.json (does not touch production P001)."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

_SERVER_ROOT = Path(__file__).resolve().parents[2]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_SERVER_ROOT / ".env")

from models.hrv import HRVReading  # noqa: E402
from modules.db import SessionLocal  # noqa: E402
from modules.csv_handlers import get_or_create_participant, _to_float  # noqa: E402

FIXTURES_DIR = Path(__file__).resolve().parent
DEFAULT_FIXTURE = FIXTURES_DIR / "seed_hrv.csv"
DEFAULT_PARTICIPANT = "EVAL_P001"
DEFAULT_REGISTRY = FIXTURES_DIR / "fixture_registry.json"


def assert_eval_participant_code(participant_code: str) -> None:
    """Eval seed replaces readings. Never allow a production code such as P001."""
    if not participant_code.startswith("EVAL_"):
        raise ValueError(
            "refusing to seed "
            f"{participant_code!r}: evaluation seed only replaces EVAL_* participants"
        )


def seed_eval_participant(
    db: Session,
    *,
    fixture_path: Path = DEFAULT_FIXTURE,
    participant_code: str = DEFAULT_PARTICIPANT,
) -> dict:
    """Replace readings for participant_code with fixture rows (idempotent exact state)."""
    assert_eval_participant_code(participant_code)
    if not fixture_path.exists():
        raise FileNotFoundError(f"fixture not found: {fixture_path}")

    participant = get_or_create_participant(db, participant_code)

    deleted = (
        db.query(HRVReading)
        .filter(HRVReading.participant_id == participant.id)
        .delete(synchronize_session=False)
    )

    inserted = 0
    with fixture_path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            recorded_at = datetime.fromisoformat(row["timestamp"])
            reading = HRVReading(
                participant_id=participant.id,
                recorded_at=recorded_at,
                rmssd=_to_float(row.get("rmssd")),
                coverage=_to_float(row.get("coverage")),
                low_frequency=_to_float(row.get("low_frequency")),
                high_frequency=_to_float(row.get("high_frequency")),
                source="eval_fixture",
            )
            db.add(reading)
            inserted += 1

    db.commit()
    return {
        "participant_code": participant_code,
        "deleted": deleted,
        "inserted": inserted,
        "fixture": str(fixture_path),
    }


def seed_all_eval_participants(
    db: Session,
    *,
    registry_path: Path = DEFAULT_REGISTRY,
) -> list[dict]:
    """Seed every registry entry with seed=true. Skip missing-participant codes."""
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    results: list[dict] = []
    for entry in registry.get("participants", []):
        if not entry.get("seed"):
            results.append(
                {
                    "participant_code": entry["code"],
                    "skipped": True,
                    "reason": "missing_participant_fixture",
                }
            )
            continue
        fixture_name = entry.get("fixture")
        if not fixture_name:
            raise ValueError(f"{entry['code']}: seed=true but fixture is null")
        fixture_path = FIXTURES_DIR / fixture_name
        info = seed_eval_participant(
            db,
            fixture_path=fixture_path,
            participant_code=entry["code"],
        )
        info["failure_mode"] = entry.get("failure_mode")
        results.append(info)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed eval participants from fixtures / registry"
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="Single fixture CSV (requires --participant-code)",
    )
    parser.add_argument(
        "--participant-code",
        default=DEFAULT_PARTICIPANT,
        help="Participant code for single-fixture seed",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Seed all participants listed in fixture_registry.json",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY,
        help="Path to fixture_registry.json",
    )
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        if args.all:
            result = seed_all_eval_participants(db, registry_path=args.registry)
        else:
            fixture = args.fixture or DEFAULT_FIXTURE
            result = seed_eval_participant(
                db,
                fixture_path=fixture,
                participant_code=args.participant_code,
            )
    except Exception as exc:
        db.rollback()
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
