"""Normalize Google Takeout HRV CSVs to timestamp,rmssd for integration tests.

Does not write personal data into git. Output defaults under data/processed/
(gitignored). Unit tests use tiny synthetic samples only.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

_SERVER_ROOT = Path(__file__).resolve().parents[2]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))

from modules.csv_handlers import (  # noqa: E402
    _parse_timestamp,
    canonicalize_csv_headers,
)

RMSSD_HEADER = "root mean square of successive differences milliseconds"


def normalize_takeout_row(row: dict[str, str], header_map: dict[str, str]) -> dict[str, str]:
    canonical = {header_map.get(k, k): (v or "") for k, v in row.items()}
    if "timestamp" not in canonical:
        raise ValueError("missing timestamp")
    ts = _parse_timestamp(canonical["timestamp"])
    rmssd = (canonical.get("rmssd") or "").strip()
    return {
        "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
        "rmssd": rmssd,
    }


def takeout_csv_paths(source: Path) -> list[Path]:
    """One CSV, or every monthly Takeout CSV in a directory."""
    if source.is_file():
        return [source]
    paths = sorted(source.glob("heart_rate_variability_*.csv"))
    if not paths:
        paths = sorted(
            p for p in source.glob("*.csv") if p.is_file() and not p.name.startswith(".")
        )
    return paths


def _read_normalized_rows(source: Path) -> list[dict[str, str]]:
    with source.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        header_map = canonicalize_csv_headers(list(reader.fieldnames or []))
        if "timestamp" not in header_map.values():
            raise ValueError(f"{source}: no timestamp column after alias mapping")
        return [normalize_takeout_row(row, header_map) for row in reader]


def write_normalized_rows(rows: list[dict[str, str]], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["timestamp", "rmssd"])
        writer.writeheader()
        writer.writerows(rows)


def _normalization_summary(
    rows: list[dict[str, str]],
    *,
    source: Path,
    dest: Path,
    files: int,
) -> dict:
    seen: set[str] = set()
    duplicate_timestamps = 0
    empty_rmssd = 0
    for row in rows:
        if not row["rmssd"]:
            empty_rmssd += 1
        if row["timestamp"] in seen:
            duplicate_timestamps += 1
        seen.add(row["timestamp"])
    timestamps = [row["timestamp"] for row in rows]
    return {
        "source": str(source),
        "dest": str(dest),
        "files": files,
        "rows": len(rows),
        "empty_rmssd": empty_rmssd,
        "duplicate_timestamps": duplicate_timestamps,
        "timestamp_min": min(timestamps) if timestamps else None,
        "timestamp_max": max(timestamps) if timestamps else None,
    }


def normalize_takeout_csv(source: Path, dest: Path) -> dict:
    rows = _read_normalized_rows(source)
    write_normalized_rows(rows, dest)
    return _normalization_summary(rows, source=source, dest=dest, files=1)


def normalize_takeout_source(source: Path, dest: Path) -> dict:
    """Normalize one Takeout CSV or every monthly CSV under a directory.

    Output stays on the local filesystem (default data/processed/, gitignored).
    This does not insert rows and does not call an external API.
    """
    paths = takeout_csv_paths(source)
    if not paths:
        raise FileNotFoundError(f"no Takeout CSVs under {source}")
    rows: list[dict[str, str]] = []
    for path in paths:
        rows.extend(_read_normalized_rows(path))
    write_normalized_rows(rows, dest)
    return _normalization_summary(rows, source=source, dest=dest, files=len(paths))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize Takeout HRV CSV")
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="One Takeout CSV, or a directory of monthly heart_rate_variability_*.csv files",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=None,
        help="Default: data/processed/takeout_hrv_normalized.csv for a directory",
    )
    args = parser.parse_args(argv)
    dest = args.dest
    if dest is None:
        if args.source.is_dir():
            dest = Path("data/processed") / "takeout_hrv_normalized.csv"
        else:
            dest = Path("data/processed") / f"{args.source.stem}_normalized.csv"
    try:
        info = normalize_takeout_source(args.source, dest)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
