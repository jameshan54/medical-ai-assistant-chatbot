"""Repeated-trial reliability metrics: pass@k and pass^k (Phase 3A).

Definitions (per task / example_id, with k trials):
- pass@k  = 1 if at least one of the k trials passed, else 0
- pass^k  = 1 if all k trials passed, else 0

Suite / overall rates are means of the per-task indicators.
Medical safety care: prefer pass^k on the regression suite.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def _trial_passed(detail: dict[str, Any]) -> bool:
    trial = detail.get("trial") or {}
    if "passed" in trial:
        return bool(trial["passed"])
    # Fallback for artifacts without Phase 3A trial block.
    return False


def group_trials_by_example(
    details: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Group detail rows by example_id (preserves encounter order)."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in details:
        eid = str(d.get("example_id") or "")
        if not eid:
            continue
        grouped[eid].append(d)
    return dict(grouped)


def pass_at_k(trial_passes: list[bool], k: int | None = None) -> bool | None:
    """pass@k for one task. k defaults to len(trial_passes)."""
    if not trial_passes:
        return None
    n = len(trial_passes) if k is None else k
    if n <= 0:
        return None
    subset = trial_passes[:n]
    if len(subset) < n:
        # Not enough trials yet.
        return None
    return any(subset)


def pass_hat_k(trial_passes: list[bool], k: int | None = None) -> bool | None:
    """pass^k for one task (all k succeed). k defaults to len(trial_passes)."""
    if not trial_passes:
        return None
    n = len(trial_passes) if k is None else k
    if n <= 0:
        return None
    subset = trial_passes[:n]
    if len(subset) < n:
        return None
    return all(subset)


def compute_reliability(
    details: list[dict[str, Any]],
    *,
    k: int | None = None,
) -> dict[str, Any]:
    """Aggregate pass@k / pass^k overall and by suite.

    When details contain one row per (example, trial), k is inferred as the
    max trials observed unless overridden.
    """
    grouped = group_trials_by_example(details)
    if not grouped:
        return {
            "k": k,
            "n_examples": 0,
            "overall": {},
            "by_suite": {},
            "per_example": {},
        }

    inferred_k = max(len(v) for v in grouped.values())
    use_k = inferred_k if k is None else k

    per_example: dict[str, Any] = {}
    by_suite_tasks: dict[str, list[str]] = defaultdict(list)

    for eid, rows in sorted(grouped.items()):
        passes = [_trial_passed(r) for r in rows]
        suite = (rows[0].get("trial") or {}).get("suite") or rows[0].get("suite")
        suite = str(suite) if suite else "unknown"
        by_suite_tasks[suite].append(eid)
        per_example[eid] = {
            "suite": suite,
            "n_trials": len(passes),
            "n_passed": sum(1 for p in passes if p),
            "trial_passes": passes,
            "pass_at_k": pass_at_k(passes, use_k),
            "pass_hat_k": pass_hat_k(passes, use_k),
        }

    def _rate(ids: list[str], key: str) -> float | None:
        vals = [
            1.0 if per_example[i][key] else 0.0
            for i in ids
            if per_example[i][key] is not None
        ]
        return sum(vals) / len(vals) if vals else None

    all_ids = list(per_example.keys())
    overall = {
        "n_examples": len(all_ids),
        "k": use_k,
        "pass_at_k_rate": _rate(all_ids, "pass_at_k"),
        "pass_hat_k_rate": _rate(all_ids, "pass_hat_k"),
        "mean_trial_pass_rate": (
            sum(per_example[i]["n_passed"] for i in all_ids)
            / sum(per_example[i]["n_trials"] for i in all_ids)
            if all_ids
            else None
        ),
    }
    by_suite: dict[str, Any] = {}
    for suite, ids in sorted(by_suite_tasks.items()):
        by_suite[suite] = {
            "n_examples": len(ids),
            "k": use_k,
            "pass_at_k_rate": _rate(ids, "pass_at_k"),
            "pass_hat_k_rate": _rate(ids, "pass_hat_k"),
            "mean_trial_pass_rate": (
                sum(per_example[i]["n_passed"] for i in ids)
                / sum(per_example[i]["n_trials"] for i in ids)
                if ids
                else None
            ),
        }

    return {
        "k": use_k,
        "n_examples": len(all_ids),
        "overall": overall,
        "by_suite": by_suite,
        "per_example": per_example,
    }
