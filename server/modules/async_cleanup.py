"""Mitigate known httpx AsyncClient cleanup noise on closed event loops.

langchain-google-genai / google.genai create sync+async httpx clients. When a
short-lived asyncio loop used by a sync API call closes, deferred
``AsyncClient.aclose()`` tasks can raise ``RuntimeError: Event loop is closed``.
That does not fail the eval result, but floods logs and can unsettle long runs.

Prefer reusing embedding/LLM clients (see ``embed_client``). This guard only
suppresses the known spurious cleanup exception.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any


def _is_closed_loop_aclose(exc: BaseException | None) -> bool:
    if not isinstance(exc, RuntimeError):
        return False
    msg = str(exc)
    return "Event loop is closed" in msg


def install_closed_loop_aclose_guard() -> None:
    """Install process-wide asyncio exception handler (idempotent)."""
    if getattr(install_closed_loop_aclose_guard, "_installed", False):
        return

    def handler(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        if _is_closed_loop_aclose(exc):
            return
        # Fall back to default stderr reporting for real failures.
        message = context.get("message", "Unhandled exception in event loop")
        print(f"asyncio: {message}: {exc}", file=sys.stderr, flush=True)

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and not loop.is_closed():
            loop.set_exception_handler(handler)
    except Exception:
        pass

    # Also cover loops created later via asyncio.run in worker threads.
    _orig_new_event_loop = asyncio.new_event_loop

    def _new_event_loop() -> asyncio.AbstractEventLoop:
        loop = _orig_new_event_loop()
        loop.set_exception_handler(handler)
        return loop

    asyncio.new_event_loop = _new_event_loop  # type: ignore[method-assign]
    install_closed_loop_aclose_guard._installed = True  # type: ignore[attr-defined]
