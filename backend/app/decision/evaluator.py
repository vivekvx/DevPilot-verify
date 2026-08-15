from __future__ import annotations

from app.decision.loader import DecisionRule


class DecisionEvaluationError(RuntimeError):
    """Raised when no rule matches and no catch-all rule was loaded.

    Should be unreachable in practice: load_decision_rules enforces that
    the last rule has an empty `when` (matches unconditionally). This is a
    defensive guard against that invariant being bypassed (e.g. rules
    constructed directly in a test or by future code that skips the
    loader), not a path this evaluator expects to hit via normal loading.
    """


def _matches(when: dict[str, str], context: dict[str, str]) -> bool:
    return all(context.get(key) == value for key, value in when.items())


def evaluate_decision(
    rules: list[DecisionRule], context: dict[str, str]
) -> tuple[str, str]:
    """First-match-wins: return the decision and rule id of the FIRST rule
    whose `when` conditions all match context. Rules after that one are
    never consulted, even if they would also match — this is what makes
    the load-bearing default-approve catch-all in decision.yaml safe: it
    only fires when nothing earlier already matched, not "unless something
    else also matched."
    """
    for rule in rules:
        if _matches(rule.when, context):
            return rule.decision, rule.id
    raise DecisionEvaluationError(
        "no decision rule matched and no catch-all rule was loaded"
    )
