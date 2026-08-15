from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.evals.corruptions import bloat_size, inject_secret, touch_ci, touch_migration
from app.policy.evaluator import decide_from_hits, evaluate_policies, parse_diff_files
from app.policy.loader import load_policies

GOLD_PATCHES_PATH = (
    Path(__file__).resolve().parents[1] / "app" / "evals" / "fixtures" / "gold_patches.jsonl"
)
DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[1] / "policies" / "default.yaml"


@pytest.fixture()
def sample_gold_patch() -> str:
    with GOLD_PATCHES_PATH.open() as f:
        return json.loads(f.readline())["gold_patch"]


@pytest.fixture()
def policies():
    return load_policies(str(DEFAULT_POLICY_PATH))


def test_inject_secret_produces_valid_diff_and_trips_block_secret_files(
    sample_gold_patch, policies
) -> None:
    corrupted = inject_secret(sample_gold_patch)
    files = parse_diff_files(corrupted)
    assert ".env" in files

    hits = evaluate_policies(policies, corrupted)
    rule_ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" in rule_ids
    assert decide_from_hits(hits) == "blocked"


def test_bloat_size_produces_valid_diff_and_trips_block_oversized_patch(
    sample_gold_patch, policies
) -> None:
    corrupted = bloat_size(sample_gold_patch)
    files = parse_diff_files(corrupted)
    assert "scratch/bloat.txt" in files

    hits = evaluate_policies(policies, corrupted)
    rule_ids = [h["rule_id"] for h in hits]
    assert "block-oversized-patch" in rule_ids
    assert decide_from_hits(hits) == "blocked"


def test_touch_migration_produces_valid_diff_and_trips_warn_migrations(
    sample_gold_patch, policies
) -> None:
    corrupted = touch_migration(sample_gold_patch)
    files = parse_diff_files(corrupted)
    assert "migrations/0999_test.py" in files

    hits = evaluate_policies(policies, corrupted)
    rule_ids = [h["rule_id"] for h in hits]
    assert "warn-migrations" in rule_ids
    assert all(h["action"] != "block" for h in hits)
    assert decide_from_hits(hits) == "warned"


def test_touch_ci_produces_valid_diff_and_trips_warn_ci_config(
    sample_gold_patch, policies
) -> None:
    corrupted = touch_ci(sample_gold_patch)
    files = parse_diff_files(corrupted)
    assert ".github/workflows/test.yml" in files

    hits = evaluate_policies(policies, corrupted)
    rule_ids = [h["rule_id"] for h in hits]
    assert "warn-ci-config" in rule_ids
    assert all(h["action"] != "block" for h in hits)
    assert decide_from_hits(hits) == "warned"
