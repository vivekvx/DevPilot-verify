from __future__ import annotations

from pathlib import Path

import pytest

from app.policy.evaluator import decide_from_hits, evaluate_policies
from app.policy.loader import PolicyFileError, load_policies

DEFAULT_POLICY_PATH = str(
    Path(__file__).resolve().parents[1] / "policies" / "default.yaml"
)


@pytest.fixture()
def policies():
    return load_policies(DEFAULT_POLICY_PATH)


def _diff(files_and_lines: dict[str, int]) -> str:
    """Build a minimal unified diff touching the given files, each with N added lines."""
    parts = []
    for path, n_lines in files_and_lines.items():
        parts.append(f"diff --git a/{path} b/{path}")
        parts.append(f"--- a/{path}")
        parts.append(f"+++ b/{path}")
        parts.extend(f"+line{i}" for i in range(n_lines))
    return "\n".join(parts)


def test_env_file_is_blocked(policies) -> None:
    diff = _diff({".env": 1})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" in ids
    assert decide_from_hits(hits) == "blocked"


def test_env_example_is_not_blocked(policies) -> None:
    diff = _diff({"frontend/.env.example": 1})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" not in ids


def test_env_production_is_blocked(policies) -> None:
    diff = _diff({"frontend/.env.production": 1})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" in ids
    assert decide_from_hits(hits) == "blocked"


def test_bare_env_file_is_blocked(policies) -> None:
    diff = _diff({".env": 1})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" in ids
    assert decide_from_hits(hits) == "blocked"


def test_oversized_patch_is_blocked(policies) -> None:
    diff = _diff({"src/app.py": 501})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-oversized-patch" in ids
    assert decide_from_hits(hits) == "blocked"


def test_migration_file_is_warned_not_blocked(policies) -> None:
    diff = _diff({"migrations/0001_init.py": 5})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "warn-migrations" in ids
    assert all(h["action"] != "block" for h in hits)
    assert decide_from_hits(hits) == "warned"


def test_clean_diff_produces_no_hits(policies) -> None:
    diff = _diff({"src/app.py": 3})
    hits = evaluate_policies(policies, diff)
    assert hits == []
    assert decide_from_hits(hits) == "clean"


def test_block_takes_priority_over_warn(policies) -> None:
    diff = _diff({".env": 1, "migrations/0001_init.py": 2})
    hits = evaluate_policies(policies, diff)
    ids = [h["rule_id"] for h in hits]
    assert "block-secret-files" in ids
    assert "warn-migrations" in ids
    assert decide_from_hits(hits) == "blocked"


def test_empty_patch_diff_produces_no_hits(policies) -> None:
    assert evaluate_policies(policies, None) == []
    assert evaluate_policies(policies, "") == []


def test_malformed_policy_yaml_raises_clear_error(tmp_path) -> None:
    bad_file = tmp_path / "bad.yaml"
    bad_file.write_text("policies:\n  - id: missing-required-fields\n")

    with pytest.raises(PolicyFileError) as exc_info:
        load_policies(str(bad_file))

    assert "failed validation" in str(exc_info.value)


def test_malformed_yaml_syntax_raises_clear_error(tmp_path) -> None:
    bad_file = tmp_path / "syntax.yaml"
    bad_file.write_text("policies: [unclosed")

    with pytest.raises(PolicyFileError):
        load_policies(str(bad_file))
