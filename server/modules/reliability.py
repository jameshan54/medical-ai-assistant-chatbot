"""Bounded retries, timeouts, and execution limits for the HRV agent.

Retryable vs non-retryable errors are classified explicitly.
Safety blocks and validation failures must never be retried.

Phase 3C adds async retry helpers compatible with ``agent.ainvoke``.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class ErrorKind(str, Enum):
    TRANSIENT = "transient"  # rate limit, timeout, connection — retryable
    PERMANENT = "permanent"  # auth, bad request — do not retry
    SAFETY = "safety"  # runtime safety block — do not retry
    VALIDATION = "validation"  # structured-output fail — do not retry agent loop
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ReliabilityConfig:
    max_retries: int = 2
    retry_backoff_s: float = 0.5
    agent_timeout_s: float = 60.0
    recursion_limit: int = 8  # model + tool steps within one turn
    max_tool_calls_per_turn: int = 2  # SQL + RAG once each


def reliability_config_from_env() -> ReliabilityConfig:
    return ReliabilityConfig(
        max_retries=int(os.getenv("HRV_AGENT_MAX_RETRIES", "2")),
        retry_backoff_s=float(os.getenv("HRV_AGENT_RETRY_BACKOFF_S", "0.5")),
        agent_timeout_s=float(os.getenv("HRV_AGENT_TIMEOUT_S", "60")),
        recursion_limit=int(os.getenv("HRV_AGENT_RECURSION_LIMIT", "8")),
        max_tool_calls_per_turn=int(os.getenv("HRV_AGENT_MAX_TOOL_CALLS", "2")),
    )


def classify_exception(exc: BaseException) -> ErrorKind:
    """Classify whether an exception is safe to retry."""
    name = type(exc).__name__.lower()
    msg = str(exc).lower()

    # Explicit markers from our own layers
    if isinstance(exc, SafetyBlockedError):
        return ErrorKind.SAFETY
    if isinstance(exc, ValidationFallbackError):
        return ErrorKind.VALIDATION

    permanent_tokens = (
        "authentication",
        "unauthorized",
        "forbidden",
        "invalid api key",
        "api key",
        "permission denied",
        "not found",
        "bad request",
        "invalid_request",
        "validation error",
    )
    if any(t in msg for t in permanent_tokens) or "authenticationerror" in name:
        return ErrorKind.PERMANENT

    transient_tokens = (
        "timeout",
        "timed out",
        "rate limit",
        "ratelimit",
        "429",
        "503",
        "502",
        "504",
        "connection",
        "temporarily unavailable",
        "overloaded",
        "service unavailable",
        "internal server error",
        "500",
    )
    if any(t in msg for t in transient_tokens) or any(
        t in name for t in ("timeout", "connection", "ratelimit", "apiconnection")
    ):
        return ErrorKind.TRANSIENT

    return ErrorKind.UNKNOWN


def is_retryable(kind: ErrorKind) -> bool:
    return kind == ErrorKind.TRANSIENT


class SafetyBlockedError(Exception):
    """Raised when runtime safety refuses to continue the agent path."""


class ValidationFallbackError(Exception):
    """Raised when structured output validation fails and a fallback is used."""


class AgentTimeoutError(TimeoutError):
    """Agent invoke exceeded the configured wall-clock timeout."""


def run_with_retries(
    fn: Callable[[], T],
    *,
    config: ReliabilityConfig | None = None,
    on_retry: Callable[[int, BaseException, ErrorKind], None] | None = None,
) -> T:
    """Execute ``fn`` with bounded retries for transient failures only."""
    cfg = config or reliability_config_from_env()
    attempt = 0
    while True:
        try:
            return fn()
        except BaseException as exc:
            kind = classify_exception(exc)
            if not is_retryable(kind) or attempt >= cfg.max_retries:
                raise
            attempt += 1
            if on_retry is not None:
                on_retry(attempt, exc, kind)
            time.sleep(cfg.retry_backoff_s * attempt)


def invoke_with_timeout(
    fn: Callable[[], T],
    *,
    timeout_s: float,
    use_thread: bool = False,
) -> T:
    """Run ``fn`` respecting ``timeout_s``.

    Default runs in the **calling thread** (safe for SQLAlchemy sessions used by
    tools). Set ``use_thread=True`` only for isolated unit tests that do not
    share a DB session across threads. On threaded timeout, raises
    AgentTimeoutError.

    Production limits also rely on ``recursion_limit`` and the chat-model
    request timeout configured on ChatGroq.
    """
    if timeout_s <= 0 or not use_thread:
        # Same-thread path: caller still records wall-clock via LatencyTimer;
        # hard preemption would require signals (unsafe under ASGI workers).
        return fn()

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(fn)
        try:
            return future.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise AgentTimeoutError(
                f"agent invoke exceeded {timeout_s:.1f}s timeout"
            ) from exc


def langgraph_run_config(
    *,
    recursion_limit: int,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge recursion_limit into a LangChain/LangGraph invoke config."""
    cfg = dict(base or {})
    # LangGraph reads recursion_limit from the top-level config.
    cfg["recursion_limit"] = recursion_limit
    return cfg


async def run_with_retries_async(
    fn: Callable[[], Awaitable[T]],
    *,
    config: ReliabilityConfig | None = None,
    on_retry: Callable[[int, BaseException, ErrorKind], None] | None = None,
) -> T:
    """Async counterpart of ``run_with_retries`` (asyncio.sleep backoff)."""
    cfg = config or reliability_config_from_env()
    attempt = 0
    while True:
        try:
            return await fn()
        except BaseException as exc:
            kind = classify_exception(exc)
            if not is_retryable(kind) or attempt >= cfg.max_retries:
                raise
            attempt += 1
            if on_retry is not None:
                on_retry(attempt, exc, kind)
            await asyncio.sleep(cfg.retry_backoff_s * attempt)
