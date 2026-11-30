import csv
import io
from datetime import datetime

from sqlalchemy.orm import Session

from models.hrv import HRVReading, Participant

COLUMN_MAP = {
    "timestamp": "recorded_at",
    "rmssd": "rmssd",
    "coverage": "coverage",
    "low_frequency": "low_frequency",
    "high_frequency": "high_frequency",
}

# Google Takeout / Health Connect style headers → canonical names
_HEADER_ALIASES = {
    "timestamp": "timestamp",
    "rmssd": "rmssd",
    "root mean square of successive differences milliseconds": "rmssd",
    "coverage": "coverage",
    "low_frequency": "low_frequency",
    "high_frequency": "high_frequency",
}


def canonicalize_csv_headers(fieldnames: list[str] | None) -> dict[str, str]:
    """Map raw CSV header → canonical column name."""
    mapping: dict[str, str] = {}
    for raw in fieldnames or []:
        key = raw.strip().lower()
        canon = _HEADER_ALIASES.get(key)
        if canon:
            mapping[raw] = canon
    return mapping


def _to_float(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return None
    return float(value)


def _parse_timestamp(value: str) -> datetime:
    raw = value.strip().replace("Z", "+00:00")
    ts = datetime.fromisoformat(raw)
    if ts.tzinfo is not None:
        ts = ts.replace(tzinfo=None)
    return ts


def get_or_create_participant(db: Session, participant_code: str) -> Participant:
    participant = (
        db.query(Participant)
        .filter(Participant.participant_code == participant_code)
        .first()
    )

    if participant is None:
        participant = Participant(participant_code=participant_code)
        db.add(participant)
        db.flush()

    return participant


def save_hrv_csv(file_bytes: bytes, participant_code: str, db: Session) -> dict:
    text = file_bytes.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    header_map = canonicalize_csv_headers(list(reader.fieldnames or []))

    participant = get_or_create_participant(db, participant_code)

    existing_times = {
        row[0]
        for row in db.query(HRVReading.recorded_at)
        .filter(HRVReading.participant_id == participant.id)
        .all()
    }

    inserted = 0
    skipped = 0

    for row in reader:
        canonical = {header_map.get(k, k): v for k, v in row.items()}
        if "timestamp" not in canonical:
            raise ValueError("CSV row missing timestamp column")
        recorded_at = _parse_timestamp(canonical["timestamp"])

        if recorded_at in existing_times:
            skipped += 1
            continue

        reading = HRVReading(
            participant_id=participant.id,
            recorded_at=recorded_at,
            rmssd=_to_float(canonical.get("rmssd")),
            coverage=_to_float(canonical.get("coverage")),
            low_frequency=_to_float(canonical.get("low_frequency")),
            high_frequency=_to_float(canonical.get("high_frequency")),
            source="csv_upload",
        )
        db.add(reading)
        existing_times.add(recorded_at)
        inserted += 1

    db.commit()

    return {"inserted": inserted, "skipped": skipped}
