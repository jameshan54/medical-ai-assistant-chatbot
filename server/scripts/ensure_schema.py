"""Create missing ORM tables on DATABASE_URL (idempotent).

Usage (from repo root):

    PYTHONPATH=server uv run python server/scripts/ensure_schema.py

Phase 4 adds ``conversations`` / ``conversation_messages``. FastAPI lifespan
also calls ``create_all`` on startup — restart the API after pulling schema
changes, or run this script once against Supabase.
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect

# Allow `python server/scripts/ensure_schema.py` from repo root.
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

load_dotenv(os.path.join(_ROOT, ".env"))
load_dotenv()  # also cwd /.env if present

from modules.db import Base  # noqa: E402
from models import hrv  # noqa: E402, F401


def main() -> None:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")

    engine = create_engine(url)
    before = set(inspect(engine).get_table_names())
    Base.metadata.create_all(bind=engine)
    after = set(inspect(engine).get_table_names())
    created = sorted(after - before)
    print("tables:", sorted(after))
    print("created:", created or "(none — already up to date)")
    for name in ("conversations", "conversation_messages"):
        print(f"  {name}: {'ok' if name in after else 'MISSING'}")
    engine.dispose()


if __name__ == "__main__":
    main()
