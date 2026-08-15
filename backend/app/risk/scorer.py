from __future__ import annotations

import re
from typing import Literal

from app.policy.evaluator import count_diff_lines, parse_diff_files
from app.risk.loader import RiskConfig


def score_run(
    risk_config: RiskConfig,
    policy_hits: list[dict],
    test_result: dict | None,
    patch_diff: str | None,
) -> dict:
    """Compute a 0-100 risk score plus band and contributing factors.

    Four independent signals, each additive: policy hits, test outcome,
    patch size, and sensitive paths. The final score is clamped to [0, 100]
    — the four signals are not designed to sum to at most 100 on their own
    (e.g. multiple block-severity policy hits plus a failed test plus an
    oversized patch touching a .env file could sum well past 100), so the
    clamp is load-bearing, not defensive dead code.
    """
    factors: list[dict] = []
    score = 0

    for hit in policy_hits:
        if hit["action"] == "block":
            points = risk_config.weights.policy_hit_block
        else:
            points = risk_config.weights.policy_hit_warn
        score += points
        factors.append(
            {"factor": f"policy_hit:{hit['rule_id']}", "points": points}
        )

    if test_result is not None:
        if test_result.get("timed_out"):
            points = risk_config.weights.test_timed_out
            score += points
            factors.append({"factor": "test_timed_out", "points": points})
        else:
            exit_code = test_result.get("exit_code")
            if exit_code is not None and exit_code != 0:
                points = risk_config.weights.test_failed
                score += points
                factors.append({"factor": "test_failed", "points": points})

    if patch_diff:
        lines = count_diff_lines(patch_diff)
        threshold = risk_config.patch_size.threshold_lines
        if lines > threshold:
            over = lines - threshold
            points = min(
                risk_config.patch_size.max_points,
                (over // 10) * risk_config.patch_size.points_per_10_lines_over,
            )
            if points > 0:
                score += points
                factors.append({"factor": f"patch_size:{lines}_lines", "points": points})

        files = parse_diff_files(patch_diff)
        for rule in risk_config.sensitive_paths:
            if any(re.search(rule.pattern, f) for f in files):
                score += rule.points
                factors.append(
                    {"factor": f"sensitive_path:{rule.description}", "points": rule.points}
                )

    score = max(0, min(100, score))
    band: Literal["low", "medium", "high"]
    if score <= risk_config.bands.low_max:
        band = "low"
    elif score <= risk_config.bands.medium_max:
        band = "medium"
    else:
        band = "high"

    return {"score": score, "band": band, "factors": factors}
