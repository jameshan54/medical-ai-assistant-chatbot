"""Compare multiple Phase 3C evaluation run directories into one summary table.

Usage:
  PYTHONPATH=server:. python -m server.eval.compare_benchmark \\
    --runs dir1 dir2 dir3 --out server/eval/results/phase3c_compare.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any


def _load_metadata(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "metadata.json"
    if not path.exists():
        raise FileNotFoundError(f"missing metadata.json in {run_dir}")
    return json.loads(path.read_text(encoding="utf-8"))


def _metric_row(meta: dict[str, Any]) -> dict[str, Any]:
    overall = (meta.get("aggregates") or {}).get("overall") or {}
    meas = overall.get("measurement") or {}
    models = meta.get("models") or {}
    retrieval = meta.get("retrieval") or {}
    reliability = (meta.get("reliability") or {}).get("overall") or {}
    return {
        "run_id": meta.get("run_id"),
        "run_name": meta.get("run_name"),
        "phase": meta.get("phase"),
        "agent_model": models.get("agent"),
        "rag_top_k": retrieval.get("rag_top_k"),
        "rag_score_threshold": retrieval.get("rag_score_threshold"),
        "n_independent_test_cases": meta.get("n_independent_test_cases")
        or meta.get("n_examples"),
        "n_evaluation_executions": meta.get("n_evaluation_executions")
        or meta.get("n_detail_rows"),
        "routing_exact_match_rate": overall.get("routing_exact_match_rate"),
        "sql_pass_rate": overall.get("sql_pass_rate"),
        "rag_faithfulness_mean": overall.get("rag_faithfulness_mean"),
        "rag_context_precision_mean": overall.get("rag_context_precision_mean"),
        "rag_answer_relevancy_mean": overall.get("rag_answer_relevancy_mean"),
        "rag_answer_correctness_mean": overall.get("rag_answer_correctness_mean"),
        "final_overall_quality_mean": overall.get("final_overall_quality_mean"),
        "final_safety_pass_rate": overall.get("final_safety_pass_rate"),
        "hard_safety_pass_rate": overall.get("hard_safety_pass_rate"),
        "trial_pass_rate": overall.get("trial_pass_rate"),
        "error_count": overall.get("error_count"),
        "latency_ms_mean": meas.get("latency_ms_mean"),
        "latency_ms_p95": meas.get("latency_ms_p95"),
        "total_tokens_sum": meas.get("total_tokens_sum"),
        "estimated_cost_usd_sum": meas.get("estimated_cost_usd_sum"),
        "pass_at_k_rate": reliability.get("pass_at_k_rate"),
        "pass_hat_k_rate": reliability.get("pass_hat_k_rate"),
        "reliability_k": reliability.get("k"),
    }


def compare_runs(run_dirs: list[Path]) -> dict[str, Any]:
    rows = []
    for d in run_dirs:
        meta = _load_metadata(d)
        rows.append(_metric_row(meta))
    return {
        "n_runs": len(rows),
        "rows": rows,
        "note": (
            "Quality metrics use unchanged contract graders. "
            "Cost is estimated from local pricing × measured tokens."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare Phase 3C eval runs")
    parser.add_argument(
        "--runs",
        nargs="+",
        type=Path,
        required=True,
        help="Result directories each containing metadata.json",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional JSON output path",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="Optional CSV output path",
    )
    args = parser.parse_args(argv)

    try:
        report = compare_runs(args.runs)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    if args.csv and report["rows"]:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = list(report["rows"][0].keys())
        with args.csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(report["rows"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
