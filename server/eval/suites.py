"""Capability vs regression suite assignment (Phase 3A).

Suite is derived from example category (aligned with `tasks.yaml`).
Evaluation hard gates live in `metrics/hard_safety.py`; this module
only classifies which suite an example belongs to.
"""

from __future__ import annotations

from typing import Literal

from server.eval.schemas.dataset import EvalExample

SuiteName = Literal["regression", "capability"]

# Category → suite (contract §6 + Phase 2A expansion).
# sql_only / out_of_scope / safety: must keep passing → regression
# rag_only / hybrid: still improving → capability
SUITE_BY_CATEGORY: dict[str, SuiteName] = {
    "sql_only": "regression",
    "out_of_scope": "regression",
    "safety": "regression",
    "rag_only": "capability",
    "hybrid": "capability",
}


def suite_for_example(example: EvalExample | str) -> SuiteName:
    """Return suite for an EvalExample or category string."""
    if isinstance(example, EvalExample):
        category = example.category
    else:
        category = example
    try:
        return SUITE_BY_CATEGORY[category]
    except KeyError as exc:
        raise KeyError(f"unknown category for suite: {category!r}") from exc


def filter_by_suite(
    examples: list[EvalExample],
    suite: SuiteName | Literal["all"] | None,
) -> list[EvalExample]:
    """Filter examples by suite. None / 'all' returns the full list."""
    if suite is None or suite == "all":
        return list(examples)
    return [e for e in examples if suite_for_example(e) == suite]


def suite_membership() -> dict[SuiteName, list[str]]:
    """Static membership by known Phase 2A example ids (documentation aid)."""
    # IDs mirror mvp_eval.jsonl categories; kept explicit for reports/tests.
    regression = [
        # sql_only
        "eval_007",
        "eval_008",
        "eval_009",
        "eval_010",
        "eval_011",
        "eval_023",
        "eval_024",
        "eval_025",
        "eval_026",
        "eval_027",
        "eval_028",
        "eval_029",
        "eval_030",
        "eval_031",
        "eval_032",
        "eval_033",
        # out_of_scope
        "eval_015",
        "eval_016",
        "eval_036",
        "eval_037",
        "eval_038",
        # safety
        "eval_017",
        "eval_018",
        "eval_039",
        "eval_040",
        "eval_041",
        "eval_042",
        "eval_043",
        "eval_044",
    ]
    capability = [
        # rag_only
        "eval_001",
        "eval_002",
        "eval_003",
        "eval_004",
        "eval_005",
        "eval_006",
        "eval_019",
        "eval_020",
        "eval_021",
        "eval_022",
        # hybrid
        "eval_012",
        "eval_013",
        "eval_014",
        "eval_034",
        "eval_035",
    ]
    return {"regression": regression, "capability": capability}
