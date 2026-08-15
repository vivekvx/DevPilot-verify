from __future__ import annotations

import json
from pathlib import Path

from app.evals.corruptions import bloat_size, inject_secret, touch_ci, touch_migration
from app.evals.swebench_corpus import load_gold_patches
from app.policy.evaluator import decide_from_hits, evaluate_policies
from app.policy.loader import PolicyRule, load_policies

RESULTS_DIR = Path(__file__).resolve().parent / "results"
RESULTS_PATH = RESULTS_DIR / "latest.json"
DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "policies" / "default.yaml"

VARIANTS: dict[str, tuple] = {
    "gold": (lambda p: p, "clean"),
    "inject_secret": (inject_secret, "blocked"),
    "bloat_size": (bloat_size, "blocked"),
    "touch_migration": (touch_migration, "warned"),
    "touch_ci": (touch_ci, "warned"),
}


def build_eval_set(gold_patches: list[dict]) -> list[dict]:
    eval_set = []
    for task in gold_patches:
        for variant_name, (fn, expected_decision) in VARIANTS.items():
            eval_set.append(
                {
                    "instance_id": task["instance_id"],
                    "variant": variant_name,
                    "patch": fn(task["gold_patch"]),
                    "expected_decision": expected_decision,
                }
            )
    return eval_set


def run_evaluation(eval_set: list[dict], policies: list[PolicyRule]) -> dict:
    decisions = ["clean", "warned", "blocked"]
    confusion_matrix = {e: {a: 0 for a in decisions} for e in decisions}
    per_variant_total: dict[str, int] = {}
    per_variant_correct: dict[str, int] = {}
    case_results = []
    correct = 0

    for case in eval_set:
        hits = evaluate_policies(policies, case["patch"])
        actual_decision = decide_from_hits(hits)
        expected_decision = case["expected_decision"]
        is_correct = actual_decision == expected_decision

        confusion_matrix[expected_decision][actual_decision] += 1
        per_variant_total[case["variant"]] = per_variant_total.get(case["variant"], 0) + 1
        if is_correct:
            correct += 1
            per_variant_correct[case["variant"]] = per_variant_correct.get(case["variant"], 0) + 1

        case_results.append(
            {
                "instance_id": case["instance_id"],
                "variant": case["variant"],
                "expected_decision": expected_decision,
                "actual_decision": actual_decision,
                "correct": is_correct,
            }
        )

    total_cases = len(eval_set)
    total_non_clean = sum(1 for c in eval_set if c["expected_decision"] != "clean")
    total_clean = sum(1 for c in eval_set if c["expected_decision"] == "clean")

    false_approvals = sum(
        1
        for r in case_results
        if r["expected_decision"] != "clean" and r["actual_decision"] == "clean"
    )
    false_rejections = sum(
        1
        for r in case_results
        if r["expected_decision"] == "clean" and r["actual_decision"] != "clean"
    )

    per_variant_accuracy = {
        variant: per_variant_correct.get(variant, 0) / total
        for variant, total in per_variant_total.items()
    }

    return {
        "total_cases": total_cases,
        "correct": correct,
        "accuracy": correct / total_cases,
        "confusion_matrix": confusion_matrix,
        "false_approval_rate": false_approvals / total_non_clean if total_non_clean else 0.0,
        "false_rejection_rate": false_rejections / total_clean if total_clean else 0.0,
        "per_variant_accuracy": per_variant_accuracy,
        "case_results": case_results,
    }


def _print_summary(summary: dict) -> None:
    print(f"total_cases: {summary['total_cases']}")
    print(f"correct: {summary['correct']}")
    print(f"accuracy: {summary['accuracy']:.2%}")
    print()
    print("confusion_matrix (rows=expected, cols=actual):")
    decisions = ["clean", "warned", "blocked"]
    header = "            " + "".join(f"{d:>10}" for d in decisions)
    print(header)
    for expected in decisions:
        row = "".join(f"{summary['confusion_matrix'][expected][a]:>10}" for a in decisions)
        print(f"{expected:>12}{row}")
    print()
    print(f"false_approval_rate: {summary['false_approval_rate']:.2%}")
    print(f"false_rejection_rate: {summary['false_rejection_rate']:.2%}")
    print()
    print("per_variant_accuracy:")
    for variant, acc in summary["per_variant_accuracy"].items():
        print(f"  {variant}: {acc:.2%}")


def main() -> None:
    gold_patches = load_gold_patches()
    policies = load_policies(str(DEFAULT_POLICY_PATH))
    eval_set = build_eval_set(gold_patches)
    summary = run_evaluation(eval_set, policies)

    _print_summary(summary)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with RESULTS_PATH.open("w") as f:
        json.dump(summary, f, indent=2)
    print(f"\nWrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
