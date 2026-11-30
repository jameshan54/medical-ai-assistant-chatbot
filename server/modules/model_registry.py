"""Phase 3C multi-model registry: IDs, pricing, tool-calling notes.

Pricing is Groq on-demand list price (USD per 1M tokens) — estimated cost
only, not an invoice. Update when providers change rates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    display_name: str
    role: str  # baseline | cost_latency | architecture_diversity
    input_usd_per_1m: float
    output_usd_per_1m: float
    tool_calling: str  # verified | expected | unknown
    selection_reason: str
    notes: str = ""

    def pricing_dict(self) -> dict[str, float]:
        return {"input": self.input_usd_per_1m, "output": self.output_usd_per_1m}


# Frozen Phase 3C benchmark set (developer-tier Groq, tool-calling verified 2026-11-30).
PHASE3C_BENCHMARK_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        model_id="openai/gpt-oss-120b",
        display_name="GPT-OSS 120B",
        role="baseline",
        input_usd_per_1m=0.15,
        output_usd_per_1m=0.60,
        tool_calling="verified",
        selection_reason=(
            "Phase 0–3B frozen agent model; strong tool use; quality baseline "
            "for fair before/after comparisons."
        ),
        notes="~500 t/s; 131K context; production model on Groq.",
    ),
    ModelSpec(
        model_id="openai/gpt-oss-20b",
        display_name="GPT-OSS 20B",
        role="cost_latency",
        input_usd_per_1m=0.075,
        output_usd_per_1m=0.30,
        tool_calling="verified",
        selection_reason=(
            "Same OSS family at half list price and higher throughput; "
            "isolates cost/latency trade-offs vs the 120B baseline."
        ),
        notes="~1000 t/s; tool calling confirmed via Groq API smoke.",
    ),
    ModelSpec(
        model_id="qwen/qwen3.8-27b",
        display_name="Qwen3.8 27B",
        role="architecture_diversity",
        input_usd_per_1m=0.80,
        output_usd_per_1m=4.00,
        tool_calling="verified",
        selection_reason=(
            "Different model family available on developer-tier Groq with "
            "verified tool calling; stress-tests routing/SQL under a non-OSS "
            "stack (higher list price)."
        ),
        notes=(
            "Preview model on Groq as of 2026-11; pricing higher than OSS. "
            "llama-3.3-70b-versatile unavailable on developer tier."
        ),
    ),
)


def get_model_spec(model_id: str) -> ModelSpec | None:
    for spec in PHASE3C_BENCHMARK_MODELS:
        if spec.model_id == model_id:
            return spec
    return None


def pricing_table() -> dict[str, dict[str, float]]:
    return {s.model_id: s.pricing_dict() for s in PHASE3C_BENCHMARK_MODELS}


def registry_snapshot() -> dict[str, Any]:
    return {
        "phase": "3C",
        "pricing_kind": "estimated_list_price",
        "pricing_source": (
            "Groq on-demand list price (USD per 1M tokens); "
            "snapshot for Phase 3C — not an invoice."
        ),
        "models": [
            {
                "model_id": s.model_id,
                "display_name": s.display_name,
                "role": s.role,
                "pricing_usd_per_1m": s.pricing_dict(),
                "tool_calling": s.tool_calling,
                "selection_reason": s.selection_reason,
                "notes": s.notes,
            }
            for s in PHASE3C_BENCHMARK_MODELS
        ],
    }
