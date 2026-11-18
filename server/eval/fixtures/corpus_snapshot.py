"""Capture RAG corpus / Pinecone metadata for eval run reproducibility."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any


def _file_sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_sql_fixture(
    fixture_path: Path | None = None,
) -> dict[str, Any]:
    path = fixture_path or (
        Path(__file__).resolve().parent / "seed_hrv.csv"
    )
    return {
        "fixture": str(path),
        "sha256": _file_sha256(path),
        "exists": path.exists(),
        "eval_sql_reference_date": os.getenv("EVAL_SQL_REFERENCE_DATE"),
    }


def snapshot_rag_corpus() -> dict[str, Any]:
    """Best-effort Pinecone index stats + config. Never raises."""
    index_name = os.getenv("PINECONE_INDEX_NAME", "medicalindex")
    info: dict[str, Any] = {
        "index_name": index_name,
        "embedding_model": "models/gemini-embedding-001",
        "pinecone_env": os.getenv("PINECONE_ENV", "us-east-1"),
    }
    api_key = os.getenv("PINECONE_API_KEY")
    if not api_key:
        info["error"] = "PINECONE_API_KEY not set"
        return info

    try:
        from pinecone import Pinecone

        pc = Pinecone(api_key=api_key)
        desc = pc.describe_index(index_name)
        # SDK may return object or dict-like
        if hasattr(desc, "to_dict"):
            desc_dict = desc.to_dict()
        elif isinstance(desc, dict):
            desc_dict = desc
        else:
            desc_dict = {
                "name": getattr(desc, "name", index_name),
                "dimension": getattr(desc, "dimension", None),
                "metric": getattr(desc, "metric", None),
                "host": getattr(desc, "host", None),
            }
        info["index_description"] = {
            "name": desc_dict.get("name", getattr(desc, "name", index_name)),
            "dimension": desc_dict.get(
                "dimension", getattr(desc, "dimension", None)
            ),
            "metric": desc_dict.get("metric", getattr(desc, "metric", None)),
            "host": desc_dict.get("host", getattr(desc, "host", None)),
        }

        index = pc.Index(index_name)
        stats = index.describe_index_stats()
        if hasattr(stats, "to_dict"):
            stats_dict = stats.to_dict()
        elif isinstance(stats, dict):
            stats_dict = stats
        else:
            stats_dict = {
                "total_vector_count": getattr(stats, "total_vector_count", None),
                "namespaces": getattr(stats, "namespaces", None),
            }
        info["total_vector_count"] = stats_dict.get("total_vector_count")
        namespaces = stats_dict.get("namespaces") or {}
        if isinstance(namespaces, dict):
            info["namespaces"] = {
                ns: (meta.get("vector_count") if isinstance(meta, dict) else meta)
                for ns, meta in namespaces.items()
            }
        else:
            info["namespaces"] = namespaces
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)

    return info


def snapshot_dataset(dataset_path: Path) -> dict[str, Any]:
    return {
        "path": str(dataset_path),
        "sha256": _file_sha256(dataset_path),
        "exists": dataset_path.exists(),
    }
