from __future__ import annotations

from pathlib import Path

import pytest

from app.decision.loader import DecisionFileError, load_decision_rules


def test_load_real_decision_yaml() -> None:
    rules = load_decision_rules("backend/policies/decision.yaml")
    assert len(rules) > 0
    assert rules[-1].when == {}  # catch-all must be last
    assert rules[-1].decision == "approved"


def test_catch_all_must_be_last_rule_raises(tmp_path: Path) -> None:
    p = tmp_path / "decision.yaml"
    p.write_text(
        """\
rules:
  - id: default-approve
    description: catch-all, but not last
    when: {}
    decision: approved
  - id: block-on-policy-block
    description: comes after the catch-all — unreachable, must be rejected
    when:
      policy_decision: blocked
    decision: blocked
"""
    )
    with pytest.raises(DecisionFileError):
        load_decision_rules(str(p))


def test_no_catch_all_at_all_raises(tmp_path: Path) -> None:
    p = tmp_path / "decision.yaml"
    p.write_text(
        """\
rules:
  - id: block-on-policy-block
    description: only rule, never a catch-all
    when:
      policy_decision: blocked
    decision: blocked
"""
    )
    with pytest.raises(DecisionFileError):
        load_decision_rules(str(p))


def test_empty_rules_list_raises(tmp_path: Path) -> None:
    p = tmp_path / "decision.yaml"
    p.write_text("rules: []\n")
    with pytest.raises(DecisionFileError):
        load_decision_rules(str(p))


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(DecisionFileError):
        load_decision_rules(str(tmp_path / "does_not_exist.yaml"))


def test_malformed_yaml_raises(tmp_path: Path) -> None:
    p = tmp_path / "decision.yaml"
    p.write_text("not: valid: yaml: [")
    with pytest.raises(DecisionFileError):
        load_decision_rules(str(p))


def test_valid_file_preserves_order(tmp_path: Path) -> None:
    p = tmp_path / "decision.yaml"
    p.write_text(
        """\
rules:
  - id: block-on-policy-block
    description: first
    when:
      policy_decision: blocked
    decision: blocked
  - id: review-on-high-risk
    description: second
    when:
      risk_band: high
    decision: requires_review
  - id: default-approve
    description: catch-all, last
    when: {}
    decision: approved
"""
    )
    rules = load_decision_rules(str(p))
    assert [r.id for r in rules] == [
        "block-on-policy-block",
        "review-on-high-risk",
        "default-approve",
    ]
