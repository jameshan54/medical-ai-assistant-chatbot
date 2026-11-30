"""Retrieval configuration for RAG tool calls.

Phase 2B changed RAG_TOP_K only (default 3). Phase 3C one-axis optimization
uses RAG_SCORE_THRESHOLD while holding top_k fixed (typically 5 post-2B).
Do not change more than one retrieval axis per experiment.
"""

from __future__ import annotations

import os

DEFAULT_RAG_TOP_K = 3
DEFAULT_RAG_SCORE_THRESHOLD = 0.0


def rag_top_k(default: int = DEFAULT_RAG_TOP_K) -> int:
    raw = (os.getenv("RAG_TOP_K") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    if value < 1:
        return default
    return value


def rag_score_threshold(default: float = DEFAULT_RAG_SCORE_THRESHOLD) -> float:
    """Minimum Pinecone similarity score to keep a match (0.0 = disabled)."""
    raw = (os.getenv("RAG_SCORE_THRESHOLD") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if value < 0.0:
        return default
    return value


def retrieval_config_snapshot() -> dict[str, float | int]:
    return {
        "rag_top_k": rag_top_k(),
        "rag_score_threshold": rag_score_threshold(),
    }
