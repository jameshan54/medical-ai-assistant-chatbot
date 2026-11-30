"""Pinecone index / namespace helpers for eval vs production corpora."""

from __future__ import annotations

import os


def pinecone_index_name() -> str:
    return os.getenv("PINECONE_INDEX_NAME", "medicalindex")


def pinecone_namespace(*, eval_mode: bool | None = None) -> str:
    """Return the Pinecone namespace for retrieval / upsert.

    - If ``eval_mode`` is True, use ``PINECONE_EVAL_NAMESPACE`` (default ``eval``).
    - If ``eval_mode`` is False, use ``PINECONE_PROD_NAMESPACE`` (default ``production``).
    - If ``eval_mode`` is None, honor ``PINECONE_NAMESPACE`` when set; otherwise
      production namespace. Eval runners should pass ``eval_mode=True`` or set
      ``PINECONE_NAMESPACE`` / ``EVAL_PINECONE_NAMESPACE``.
    """
    explicit = (os.getenv("PINECONE_NAMESPACE") or "").strip()
    if eval_mode is None and explicit:
        return explicit

    use_eval = eval_mode
    if use_eval is None:
        flag = (os.getenv("EVAL_PINECONE_NAMESPACE") or "").strip().lower()
        use_eval = flag in {"1", "true", "yes", "eval"}

    if use_eval:
        return (os.getenv("PINECONE_EVAL_NAMESPACE") or "eval").strip() or "eval"
    return (os.getenv("PINECONE_PROD_NAMESPACE") or "production").strip() or "production"
