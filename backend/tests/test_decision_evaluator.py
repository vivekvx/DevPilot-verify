from __future__ import annotations

import pytest

from app.decision.evaluator import DecisionEvaluationError, evaluate_decision
from app.decision.loader import DecisionRule

BLOCK_ON_POLICY_BLOCK = DecisionRule(
    id="block-on-policy-block",
    description="Policy layer already flagged this patch as blocked.",
    when={"policy_decision": "blocked"},
    decision="blocked",
)
REVIEW_ON_HIGH_RISK = DecisionRule(
    id="review-on-high-risk",
    description="Composite risk score is in the high band.",
    when={"risk_band": "high"},
    decision="requires_review",
)
DEFAULT_APPROVE = DecisionRule(
    id="default-approve",
    description="No block or review condition matched.",
    when={},
    decision="approved",
)


def test_first_match_wins_blocks_even_though_catch_all_also_matches() -> None:
    """The exact proof: rule ordering
    [block-on-policy-block, review-on-high-risk, default-approve] against a
    state that matches BOTH block-on-policy-block (policy_decision=blocked)
    AND default-approve (its `when: {}` matches everything, including this
    context) must return "blocked", not "approved". An evaluator that
    "evaluates all rules and combines results" instead of first-match-wins
    would let the catch-all's `approved` win (or at least contend), which
    silently defaults every run to approved — this test fails immediately
    under that implementation.
    """
    rules = [BLOCK_ON_POLICY_BLOCK, REVIEW_ON_HIGH_RISK, DEFAULT_APPROVE]
    context = {
        "policy_decision": "blocked",  # matches rule 1
        "risk_band": "low",  # does NOT match rule 2 (risk_band=high)
        "test_outcome": "passed",
    }
    # context also trivially matches DEFAULT_APPROVE (when={} matches
    # anything) — first-match-wins means that must not matter here.

    decision, matched_rule_id = evaluate_decision(rules, context)

    assert decision == "blocked"
    assert matched_rule_id == "block-on-policy-block"


def test_first_match_wins_picks_earlier_of_two_matching_non_catch_all_rules() -> None:
    # Both rule 1 and rule 2 match; rule 1 must win by position, not by
    # any notion of severity or specificity.
    rules = [BLOCK_ON_POLICY_BLOCK, REVIEW_ON_HIGH_RISK, DEFAULT_APPROVE]
    context = {"policy_decision": "blocked", "risk_band": "high", "test_outcome": "passed"}

    decision, matched_rule_id = evaluate_decision(rules, context)

    assert decision == "blocked"
    assert matched_rule_id == "block-on-policy-block"


def test_falls_through_to_catch_all_when_nothing_else_matches() -> None:
    rules = [BLOCK_ON_POLICY_BLOCK, REVIEW_ON_HIGH_RISK, DEFAULT_APPROVE]
    context = {"policy_decision": "clean", "risk_band": "low", "test_outcome": "passed"}

    decision, matched_rule_id = evaluate_decision(rules, context)

    assert decision == "approved"
    assert matched_rule_id == "default-approve"


def test_middle_rule_matches_when_first_does_not() -> None:
    rules = [BLOCK_ON_POLICY_BLOCK, REVIEW_ON_HIGH_RISK, DEFAULT_APPROVE]
    context = {"policy_decision": "clean", "risk_band": "high", "test_outcome": "passed"}

    decision, matched_rule_id = evaluate_decision(rules, context)

    assert decision == "requires_review"
    assert matched_rule_id == "review-on-high-risk"


def test_no_matching_rule_and_no_catch_all_raises() -> None:
    # Bypasses load_decision_rules' catch-all enforcement on purpose, to
    # confirm the evaluator itself still fails safely (raises) rather than
    # returning an undefined decision when that invariant doesn't hold.
    rules = [BLOCK_ON_POLICY_BLOCK]
    context = {"policy_decision": "clean", "risk_band": "low", "test_outcome": "passed"}

    with pytest.raises(DecisionEvaluationError):
        evaluate_decision(rules, context)


def test_multi_key_when_requires_all_keys_to_match() -> None:
    rule = DecisionRule(
        id="both", description="d", when={"policy_decision": "warned", "risk_band": "medium"},
        decision="requires_review",
    )
    rules = [rule, DEFAULT_APPROVE]

    # Only one of the two keys matches — must fall through to catch-all.
    decision, matched_rule_id = evaluate_decision(
        rules, {"policy_decision": "warned", "risk_band": "low"}
    )
    assert decision == "approved"
    assert matched_rule_id == "default-approve"

    # Both keys match — rule wins.
    decision, matched_rule_id = evaluate_decision(
        rules, {"policy_decision": "warned", "risk_band": "medium"}
    )
    assert decision == "requires_review"
    assert matched_rule_id == "both"
