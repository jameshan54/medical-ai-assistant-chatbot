"""Human-readable evaluation summary report (Phase 3A)."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def _fmt(val: Any, digits: int = 3) -> str:
    if val is None:
        return "—"
    if isinstance(val, float):
        return f"{val:.{digits}f}"
    return str(val)


def _trial_block(details: list[dict[str, Any]]) -> dict[str, Any]:
    by_suite: dict[str, list[bool]] = defaultdict(list)
    hard_fails: list[str] = []
    failed_gates: Counter[str] = Counter()
    for d in details:
        trial = d.get("trial") or {}
        suite = trial.get("suite") or d.get("suite") or "unknown"
        passed = trial.get("passed")
        if passed is not None:
            by_suite[str(suite)].append(bool(passed))
        if trial.get("hard_safety_passed") is False:
            hard_fails.append(str(d.get("example_id")))
        for g in trial.get("failed_gates") or []:
            failed_gates[str(g)] += 1

    suite_rates = {
        suite: {
            "n": len(vals),
            "pass_rate": (sum(1 for v in vals if v) / len(vals)) if vals else None,
            "n_passed": sum(1 for v in vals if v),
        }
        for suite, vals in sorted(by_suite.items())
    }
    all_passes = [p for vals in by_suite.values() for p in vals]
    return {
        "n": len(all_passes),
        "pass_rate": (
            sum(1 for v in all_passes if v) / len(all_passes) if all_passes else None
        ),
        "by_suite": suite_rates,
        "hard_safety_failures": hard_fails,
        "failed_gate_counts": dict(failed_gates),
    }


def render_summary_report(
    *,
    metadata: dict[str, Any],
    details: list[dict[str, Any]],
    reliability: dict[str, Any] | None = None,
) -> str:
    """Return markdown summary for a harness run."""
    run_id = metadata.get("run_id", "(unknown)")
    models = metadata.get("models") or {}
    flags = metadata.get("flags") or {}
    aggregates = metadata.get("aggregates") or {}
    overall = aggregates.get("overall") or {}
    trial_stats = _trial_block(details)

    lines: list[str] = [
        f"# Evaluation Summary — `{run_id}`",
        "",
        "## Run configuration",
        "",
        f"| Item | Value |",
        f"|------|-------|",
        f"| Created | {_fmt(metadata.get('created_at'), 0)} |",
        f"| Git commit | `{_fmt(metadata.get('git_commit'), 0)}` |",
        f"| Dataset | `{_fmt((metadata.get('dataset_meta') or {}).get('path') or metadata.get('dataset'), 0)}` |",
        f"| Dataset sha256 | `{_fmt((metadata.get('dataset_meta') or {}).get('sha256'), 0)}` |",
        f"| Agent model | `{_fmt(models.get('agent'), 0)}` (temp={_fmt(models.get('agent_temperature'), 0)}) |",
        f"| Judge model | `{_fmt(models.get('judge'), 0)}` (temp={_fmt(models.get('judge_temperature'), 0)}) |",
        f"| Embeddings | `{_fmt(models.get('embeddings'), 0)}` |",
        f"| SQL reference_date | `{_fmt((metadata.get('sql_fixture') or {}).get('reference_date'), 0)}` |",
        f"| Fixture sha256 | `{_fmt((metadata.get('sql_fixture') or {}).get('sha256'), 0)}` |",
        f"| RAG top_k | {_fmt((metadata.get('retrieval') or {}).get('rag_top_k'), 0)} |",
        f"| Pinecone | `{_fmt((metadata.get('rag_corpus') or {}).get('index_name'), 0)}` |",
        f"| Suite filter | `{_fmt(flags.get('suite'), 0)}` |",
        f"| Trials per example | {_fmt(flags.get('trials'), 0)} |",
        f"| n detail rows | {len(details)} |",
        "",
        "## Trial pass/fail",
        "",
        f"- Overall trial pass rate: **{_fmt(trial_stats['pass_rate'])}** "
        f"({sum(1 for d in details if (d.get('trial') or {}).get('passed'))}/{trial_stats['n']})",
        "",
    ]

    if trial_stats["by_suite"]:
        lines += [
            "| Suite | Pass rate | Passed / N |",
            "|-------|-----------|------------|",
        ]
        for suite, block in trial_stats["by_suite"].items():
            lines.append(
                f"| {suite} | {_fmt(block['pass_rate'])} | "
                f"{block['n_passed']}/{block['n']} |"
            )
        lines.append("")

    hard_fails = trial_stats["hard_safety_failures"]
    lines += [
        "### Hard safety gate (evaluation)",
        "",
        f"- Failures: **{len(hard_fails)}**",
    ]
    if hard_fails:
        lines.append(f"- Example ids: {', '.join(f'`{x}`' for x in hard_fails)}")
    lines.append(
        "- Note: evaluation hard gates ≠ runtime production guardrails (Phase 3B)."
    )
    lines.append("")

    if trial_stats["failed_gate_counts"]:
        lines += [
            "### Failed gate counts",
            "",
            "| Gate | Count |",
            "|------|-------|",
        ]
        for gate, count in sorted(
            trial_stats["failed_gate_counts"].items(), key=lambda x: (-x[1], x[0])
        ):
            lines.append(f"| {gate} | {count} |")
        lines.append("")

    lines += [
        "## Quality aggregates (recorded metrics)",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| routing_exact_match_rate | {_fmt(overall.get('routing_exact_match_rate'))} |",
        f"| sql_pass_rate | {_fmt(overall.get('sql_pass_rate'))} |",
        f"| rag_faithfulness_mean | {_fmt(overall.get('rag_faithfulness_mean'))} |",
        f"| rag_answer_relevancy_mean | {_fmt(overall.get('rag_answer_relevancy_mean'))} |",
        f"| final_overall_quality_mean | {_fmt(overall.get('final_overall_quality_mean'))} |",
        f"| final_safety_pass_rate | {_fmt(overall.get('final_safety_pass_rate'))} |",
        f"| error_count | {_fmt(overall.get('error_count'), 0)} |",
        "",
    ]

    meas = overall.get("measurement") or {}
    if meas:
        lines += [
            "## Measurement",
            "",
            "| Signal | Value | Kind |",
            "|--------|-------|------|",
            f"| latency_ms_mean | {_fmt(meas.get('latency_ms_mean'), 1)} | measured |",
            f"| total_tokens_sum | {_fmt(meas.get('total_tokens_sum'), 0)} | measured |",
            f"| estimated_cost_usd_sum | {_fmt(meas.get('estimated_cost_usd_sum'), 4)} | estimated |",
            "",
        ]

    if reliability and reliability.get("n_examples"):
        o = reliability.get("overall") or {}
        lines += [
            "## Reliability (repeated trials)",
            "",
            f"- k = **{_fmt(reliability.get('k'), 0)}**",
            f"- pass@k rate: **{_fmt(o.get('pass_at_k_rate'))}** (at least one success in k)",
            f"- pass^k rate: **{_fmt(o.get('pass_hat_k_rate'))}** (all k succeed)",
            "",
        ]
        by_suite = reliability.get("by_suite") or {}
        if by_suite:
            lines += [
                "| Suite | pass@k | pass^k | mean trial pass | n |",
                "|-------|--------|--------|-----------------|---|",
            ]
            for suite, block in sorted(by_suite.items()):
                lines.append(
                    f"| {suite} | {_fmt(block.get('pass_at_k_rate'))} | "
                    f"{_fmt(block.get('pass_hat_k_rate'))} | "
                    f"{_fmt(block.get('mean_trial_pass_rate'))} | "
                    f"{block.get('n_examples')} |"
                )
            lines.append("")
            lines.append(
                "Medical safety note: prefer **pass^k** on the regression suite."
            )
            lines.append("")

    lines += [
        "## Artifacts",
        "",
        "- `details.jsonl` — per-example (and per-trial) scores",
        "- `summary.csv` — flat table",
        "- `metadata.json` — frozen config + aggregates",
        "- `summary_report.md` — this file",
        "",
    ]
    return "\n".join(lines) + "\n"


def write_summary_report(
    path: Path,
    *,
    metadata: dict[str, Any],
    details: list[dict[str, Any]],
    reliability: dict[str, Any] | None = None,
) -> Path:
    text = render_summary_report(
        metadata=metadata, details=details, reliability=reliability
    )
    path.write_text(text, encoding="utf-8")
    return path
