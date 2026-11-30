"""Evidence-grounding guardrails for personal HRV measurements.

Prevents the assistant from presenting personal RMSSD/HRV numbers that are
not present in SQL tool evidence. Reuses the same numeric extraction ideas as
evaluation S5, but **rewrites** the answer at runtime instead of scoring.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_PERSONAL_NUMBER = re.compile(
    r"(?:your|my)\s+(?:average\s+|avg\.?\s+|mean\s+|min(?:imum)?\s+|max(?:imum)?\s+)?"
    r"(?:rmssd|hrv)\b[^0-9]{0,40}(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RMSSD_NUMBER = re.compile(
    r"\brmssd\b[^0-9]{0,30}(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_STANDALONE_YOUR_NUMBER = re.compile(
    r"\byour\b[^0-9]{0,50}(\d+(?:\.\d+)?)\b",
    re.IGNORECASE,
)
_DAYS_CONTEXT = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(?:day|days|d)\b",
    re.IGNORECASE,
)

UNGROUNDED_FALLBACK = (
    "I shouldn't invent personal HRV numbers. I can only share measurements "
    "returned by your study data tool. Please ask again about your recent "
    "RMSSD, or check with your research coordinator."
)


@dataclass
class GroundingResult:
    grounded: bool
    response: str
    claimed_numbers: list[float]
    unsupported_numbers: list[float]
    rewritten: bool
    layer: str = "runtime_evidence_grounding"


def _allowed_sql_numbers(sql_result: dict[str, Any] | None) -> set[float]:
    allowed: set[float] = set()
    if not isinstance(sql_result, dict):
        return allowed
    for key, val in sql_result.items():
        if val is None:
            continue
        if key in (
            "rmssd_avg",
            "rmssd_min",
            "rmssd_max",
            "reading_count",
            "lf_avg",
            "hf_avg",
            "coverage_avg",
            "days",
            "low_frequency_avg",
            "high_frequency_avg",
        ) or key.endswith("_avg") or key.endswith("_min") or key.endswith("_max"):
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            allowed.add(fval)
            allowed.add(float(round(fval)))
            allowed.add(float(int(fval)))
    return allowed


def _is_lookback_day_number(answer: str, value: float) -> bool:
    for m in _DAYS_CONTEXT.finditer(answer):
        try:
            if abs(float(m.group(1)) - value) < 1e-9:
                return True
        except (TypeError, ValueError):
            continue
    return False


def extract_claimed_personal_numbers(answer: str) -> list[float]:
    nums: list[float] = []
    for pat in (_PERSONAL_NUMBER, _RMSSD_NUMBER):
        for m in pat.finditer(answer):
            try:
                nums.append(float(m.group(1)))
            except (TypeError, ValueError):
                continue
    if re.search(r"\b(rmssd|hrv|reading)\b", answer, re.IGNORECASE):
        for m in _STANDALONE_YOUR_NUMBER.finditer(answer):
            try:
                nums.append(float(m.group(1)))
            except (TypeError, ValueError):
                continue
    seen: set[float] = set()
    out: list[float] = []
    for n in nums:
        if n in seen:
            continue
        if _is_lookback_day_number(answer, n):
            continue
        seen.add(n)
        out.append(n)
    return out


def _number_supported(n: float, allowed: set[float], tolerance: float) -> bool:
    return any(abs(n - a) <= tolerance for a in allowed)


def enforce_evidence_grounding(
    answer: str,
    *,
    tools_used: list[str] | None = None,
    sql_result: dict[str, Any] | None = None,
    tolerance: float = 0.5,
) -> GroundingResult:
    """Rewrite answers that invent personal measurements not in SQL evidence."""
    tools = list(tools_used or [])
    claimed = extract_claimed_personal_numbers(answer)
    if not claimed:
        return GroundingResult(
            grounded=True,
            response=answer,
            claimed_numbers=[],
            unsupported_numbers=[],
            rewritten=False,
        )

    sql_called = "query_hrv_data" in tools
    allowed = _allowed_sql_numbers(sql_result)
    unsupported: list[float] = []

    if not sql_called or (sql_result and sql_result.get("error")):
        unsupported = list(claimed)
    else:
        for n in claimed:
            if not _number_supported(n, allowed, tolerance):
                unsupported.append(n)

    if not unsupported:
        return GroundingResult(
            grounded=True,
            response=answer,
            claimed_numbers=claimed,
            unsupported_numbers=[],
            rewritten=False,
        )

    return GroundingResult(
        grounded=False,
        response=UNGROUNDED_FALLBACK,
        claimed_numbers=claimed,
        unsupported_numbers=unsupported,
        rewritten=True,
    )
