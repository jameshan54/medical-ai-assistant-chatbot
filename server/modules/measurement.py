"""Per-query latency, token usage, and estimated LLM cost.

Token counts taken from LangChain AIMessage.usage_metadata are **measured**.
USD cost derived from a local pricing table is **estimated** (not billed amount).
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

# Groq on-demand list prices (USD per 1M tokens). Source: console.groq.com/docs
# and groq.com pricing pages as of 2026-11. Update when providers change rates.
# cost_usd computed with these rates is always kind="estimated".
# Phase 3C extends the table for multi-model benchmarks (see model_registry).
PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "openai/gpt-oss-120b": {"input": 0.15, "output": 0.60},
    "openai/gpt-oss-20b": {"input": 0.075, "output": 0.30},
    "qwen/qwen3.8-27b": {"input": 0.80, "output": 4.00},
    "openai/gpt-oss-safeguard-20b": {"input": 0.075, "output": 0.30},
}
PRICING_SOURCE = (
    "Groq on-demand list price (input/output USD per 1M tokens); "
    "snapshot used for Phase 2B/3C estimates — not an invoice."
)
DEFAULT_MODEL = "openai/gpt-oss-120b"


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    source: str = "missing"  # measured | missing
    n_llm_messages: int = 0


@dataclass
class MeasurementRecord:
    """One agent query measurement (excludes judge/RAGAS nested calls)."""

    latency_ms: float | None = None
    latency_source: str = "missing"  # measured | missing
    tokens: TokenUsage = field(default_factory=TokenUsage)
    estimated_cost_usd: float | None = None
    cost_kind: str = "missing"  # estimated | missing
    cost_model: str | None = None
    pricing_source: str | None = None
    rag_top_k: int | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


class LatencyTimer:
    """Wall-clock timer for one agent invoke.

    ``elapsed_ms`` is available while still inside the ``with`` block (important
    because agent helpers often ``return`` from inside the context manager
    before ``__exit__`` runs).
    """

    def __init__(self) -> None:
        self._start: float | None = None
        self._stopped_ms: float | None = None

    def __enter__(self) -> LatencyTimer:
        self._start = time.perf_counter()
        self._stopped_ms = None
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def stop(self) -> float | None:
        if self._stopped_ms is None and self._start is not None:
            self._stopped_ms = (time.perf_counter() - self._start) * 1000.0
        return self._stopped_ms

    @property
    def elapsed_ms(self) -> float | None:
        if self._stopped_ms is not None:
            return self._stopped_ms
        if self._start is None:
            return None
        return (time.perf_counter() - self._start) * 1000.0


def extract_token_usage_from_messages(messages: list[Any]) -> TokenUsage:
    """Sum usage_metadata across AI messages. Measured when present."""
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    n = 0
    for msg in messages:
        usage = getattr(msg, "usage_metadata", None)
        if not usage:
            # Groq / some providers put counts on response_metadata.token_usage
            meta = getattr(msg, "response_metadata", None) or {}
            if isinstance(meta, dict):
                usage = meta.get("token_usage") or meta.get("usage")
        if not usage:
            continue
        if isinstance(usage, dict):
            inp = usage.get("input_tokens")
            if inp is None:
                inp = usage.get("prompt_tokens")
            out = usage.get("output_tokens")
            if out is None:
                out = usage.get("completion_tokens")
            tot = usage.get("total_tokens")
        else:
            inp = getattr(usage, "input_tokens", None)
            out = getattr(usage, "output_tokens", None)
            tot = getattr(usage, "total_tokens", None)
        if inp is None and out is None and tot is None:
            continue
        n += 1
        input_tokens += int(inp or 0)
        output_tokens += int(out or 0)
        if tot is not None:
            total_tokens += int(tot)
        else:
            total_tokens += int(inp or 0) + int(out or 0)

    if n == 0:
        return TokenUsage(source="missing")
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        source="measured",
        n_llm_messages=n,
    )


def estimate_llm_cost_usd(
    input_tokens: int,
    output_tokens: int,
    *,
    model: str = DEFAULT_MODEL,
) -> tuple[float | None, str | None]:
    """Return (estimated_usd, pricing_note). Never claims to be billed cost."""
    rates = PRICING_USD_PER_1M.get(model) or PRICING_USD_PER_1M.get(
        model.split("/")[-1]  # unlikely alias
    )
    if rates is None:
        # Try suffix match for known family
        for key, val in PRICING_USD_PER_1M.items():
            if model.endswith(key.split("/")[-1]) or key.endswith(model):
                rates = val
                break
    if rates is None:
        return None, None
    usd = (input_tokens / 1_000_000.0) * rates["input"] + (
        output_tokens / 1_000_000.0
    ) * rates["output"]
    return usd, PRICING_SOURCE


def build_measurement(
    *,
    latency_ms: float | None,
    messages: list[Any] | None,
    model: str,
    rag_top_k: int | None = None,
) -> MeasurementRecord:
    tokens = (
        extract_token_usage_from_messages(messages or [])
        if messages is not None
        else TokenUsage(source="missing")
    )
    cost_usd: float | None = None
    cost_kind = "missing"
    pricing_source: str | None = None
    if tokens.source == "measured":
        cost_usd, pricing_source = estimate_llm_cost_usd(
            tokens.input_tokens,
            tokens.output_tokens,
            model=model,
        )
        if cost_usd is not None:
            cost_kind = "estimated"

    return MeasurementRecord(
        latency_ms=latency_ms,
        latency_source="measured" if latency_ms is not None else "missing",
        tokens=tokens,
        estimated_cost_usd=cost_usd,
        cost_kind=cost_kind,
        cost_model=model if cost_kind == "estimated" else None,
        pricing_source=pricing_source,
        rag_top_k=rag_top_k,
    )


def aggregate_measurements(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate measurement dicts from details.jsonl rows."""
    latencies: list[float] = []
    input_tokens: list[int] = []
    output_tokens: list[int] = []
    total_tokens: list[int] = []
    costs: list[float] = []
    n_measured_latency = 0
    n_measured_tokens = 0
    n_estimated_cost = 0

    for raw in records:
        if not isinstance(raw, dict):
            continue
        lat = raw.get("latency_ms")
        if lat is not None and raw.get("latency_source") == "measured":
            latencies.append(float(lat))
            n_measured_latency += 1
        tok = raw.get("tokens") or {}
        if tok.get("source") == "measured":
            n_measured_tokens += 1
            input_tokens.append(int(tok.get("input_tokens") or 0))
            output_tokens.append(int(tok.get("output_tokens") or 0))
            total_tokens.append(int(tok.get("total_tokens") or 0))
        if raw.get("cost_kind") == "estimated" and raw.get("estimated_cost_usd") is not None:
            costs.append(float(raw["estimated_cost_usd"]))
            n_estimated_cost += 1

    def _mean(xs: list[float]) -> float | None:
        return sum(xs) / len(xs) if xs else None

    def _sum(xs: list[float] | list[int]) -> float | None:
        return float(sum(xs)) if xs else None

    return {
        "n_with_measurement": len(records),
        "latency_ms_mean": _mean(latencies),
        "latency_ms_p50": _percentile(latencies, 50),
        "latency_ms_p95": _percentile(latencies, 95),
        "n_measured_latency": n_measured_latency,
        "input_tokens_sum": _sum(input_tokens),
        "output_tokens_sum": _sum(output_tokens),
        "total_tokens_sum": _sum(total_tokens),
        "total_tokens_mean": _mean([float(x) for x in total_tokens]),
        "n_measured_tokens": n_measured_tokens,
        "estimated_cost_usd_sum": _sum(costs),
        "estimated_cost_usd_mean": _mean(costs),
        "n_estimated_cost": n_estimated_cost,
        "cost_note": (
            "estimated_cost_usd uses local pricing table × measured tokens; "
            "not provider invoice."
        ),
    }


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(ordered) - 1)
    if f == c:
        return ordered[f]
    return ordered[f] + (ordered[c] - ordered[f]) * (k - f)
