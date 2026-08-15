from __future__ import annotations

from app.risk.loader import (
    PatchSizeConfig,
    RiskBands,
    RiskConfig,
    RiskWeights,
    SensitivePathRule,
)
from app.risk.scorer import score_run

CONFIG = RiskConfig(
    weights=RiskWeights(
        policy_hit_block=40, policy_hit_warn=15, test_failed=30, test_timed_out=20
    ),
    patch_size=PatchSizeConfig(
        threshold_lines=100, points_per_10_lines_over=2, max_points=20
    ),
    sensitive_paths=[
        SensitivePathRule(pattern=r"\.env$", points=25, description="touches a .env file"),
    ],
    bands=RiskBands(low_max=39, medium_max=69),
)

SMALL_DIFF = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"


def test_clean_run_scores_zero_and_low_band() -> None:
    result = score_run(CONFIG, [], {"exit_code": 0, "timed_out": False}, SMALL_DIFF)
    assert result["score"] == 0
    assert result["band"] == "low"
    assert result["factors"] == []


def test_policy_block_hit_adds_points() -> None:
    hits = [{"rule_id": "block-secret-files", "action": "block"}]
    result = score_run(CONFIG, hits, None, SMALL_DIFF)
    assert result["score"] == 40
    assert result["band"] == "medium"  # 40 > low_max (39)
    assert result["factors"] == [{"factor": "policy_hit:block-secret-files", "points": 40}]


def test_policy_warn_hit_adds_fewer_points() -> None:
    hits = [{"rule_id": "warn-migrations", "action": "warn"}]
    result = score_run(CONFIG, hits, None, SMALL_DIFF)
    assert result["score"] == 15


def test_failed_test_adds_points() -> None:
    result = score_run(CONFIG, [], {"exit_code": 1, "timed_out": False}, SMALL_DIFF)
    assert result["score"] == 30
    assert result["factors"] == [{"factor": "test_failed", "points": 30}]


def test_timed_out_test_takes_priority_over_exit_code() -> None:
    result = score_run(CONFIG, [], {"exit_code": None, "timed_out": True}, SMALL_DIFF)
    assert result["score"] == 20
    assert result["factors"] == [{"factor": "test_timed_out", "points": 20}]


def test_passing_test_adds_nothing() -> None:
    result = score_run(CONFIG, [], {"exit_code": 0, "timed_out": False}, SMALL_DIFF)
    assert result["score"] == 0


def test_rejected_test_none_exit_code_adds_nothing() -> None:
    # e.g. command not in allowlist — exit_code is None but timed_out is False.
    result = score_run(
        CONFIG, [], {"exit_code": None, "timed_out": False, "stderr": "not in allowlist"}, SMALL_DIFF
    )
    assert result["score"] == 0


def test_oversized_patch_adds_capped_points() -> None:
    # 100-line threshold, 2 pts per 10 lines over, capped at 20.
    diff = "--- a/x.py\n+++ b/x.py\n" + "".join(f"+line{i}\n" for i in range(300))
    result = score_run(CONFIG, [], None, diff)
    assert result["score"] == 20  # capped, not (300//10)*2 = 60
    assert result["factors"] == [{"factor": "patch_size:300_lines", "points": 20}]


def test_sensitive_path_adds_points() -> None:
    diff = "--- a/config/.env\n+++ b/config/.env\n@@ -0,0 +1 @@\n+SECRET=1\n"
    result = score_run(CONFIG, [], None, diff)
    assert result["score"] == 25
    assert result["factors"] == [
        {"factor": "sensitive_path:touches a .env file", "points": 25}
    ]


def test_score_clamped_to_100() -> None:
    hits = [
        {"rule_id": "r1", "action": "block"},
        {"rule_id": "r2", "action": "block"},
        {"rule_id": "r3", "action": "block"},
    ]
    diff = "--- a/config/.env\n+++ b/config/.env\n" + "".join(f"+l{i}\n" for i in range(300))
    result = score_run(CONFIG, hits, {"exit_code": 1, "timed_out": False}, diff)
    # 3*40 + 30 + 20 (capped) + 25 = 195, clamped to 100.
    assert result["score"] == 100
    assert result["band"] == "high"


def test_medium_band() -> None:
    hits = [{"rule_id": "r1", "action": "warn"}]  # 15 points
    result = score_run(CONFIG, hits, {"exit_code": 1, "timed_out": False}, SMALL_DIFF)  # +30
    assert result["score"] == 45  # low_max(39) < 45 <= medium_max(69)
    assert result["band"] == "medium"


def test_score_just_over_medium_max_is_high() -> None:
    hits = [{"rule_id": "r1", "action": "block"}]  # 40 points
    result = score_run(CONFIG, hits, {"exit_code": 1, "timed_out": False}, SMALL_DIFF)  # +30
    assert result["score"] == 70
    assert result["band"] == "high"  # > medium_max (69)
