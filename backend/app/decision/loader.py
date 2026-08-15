from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, TypeAdapter, ValidationError


class DecisionRule(BaseModel):
    id: str
    description: str
    when: dict[str, str] = {}
    decision: Literal["approved", "requires_review", "blocked"]


class DecisionFileError(RuntimeError):
    """Raised when the decision file is missing, malformed, or fails validation."""


_DecisionRulesAdapter = TypeAdapter(list[DecisionRule])


def _resolve_path(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_file():
        return candidate

    # The app conventionally runs with cwd inside backend/, so a path
    # written relative to the repo root (e.g. "backend/policies/x.yaml")
    # won't resolve from there. Fall back to resolving relative to the
    # backend/ directory (two levels up from this file: decision/ -> app/).
    backend_dir = Path(__file__).resolve().parents[2]
    fallback = (
        backend_dir / Path(path).relative_to("backend")
        if path.startswith("backend/")
        else backend_dir / path
    )
    if fallback.is_file():
        return fallback

    return candidate


def default_decision_rules() -> list[DecisionRule]:
    """A single catch-all rule: every run is approved.

    Used when build_graph() isn't given decision_rules (tests that don't
    care about the decision layer). Production always loads the real
    backend/policies/decision.yaml via app.main's lifespan.
    """
    return [
        DecisionRule(
            id="default-approve",
            description="No decision rules configured; default-approve fallback.",
            when={},
            decision="approved",
        )
    ]


def load_decision_rules(path: str) -> list[DecisionRule]:
    resolved = _resolve_path(path)

    try:
        raw_text = resolved.read_text()
    except OSError as exc:
        raise DecisionFileError(f"could not read decision file {path!r}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise DecisionFileError(f"decision file {path!r} is not valid YAML: {exc}") from exc

    if not isinstance(raw, dict) or "rules" not in raw:
        raise DecisionFileError(
            f"decision file {path!r} must be a mapping with a top-level 'rules' key"
        )

    try:
        rules = _DecisionRulesAdapter.validate_python(raw["rules"])
    except ValidationError as exc:
        raise DecisionFileError(f"decision file {path!r} failed validation: {exc}") from exc

    if not rules:
        raise DecisionFileError(f"decision file {path!r} has no rules")

    # First-match-wins only terminates in a decision if something always
    # matches. Without this, a run whose state matches no earlier rule
    # would fall through evaluate_decision with no decision at all — enforce
    # the catch-all here, at load time, rather than discovering the gap
    # from a run that fell through it.
    if rules[-1].when:
        raise DecisionFileError(
            f"decision file {path!r} must end with a catch-all rule (empty 'when') "
            "so first-match-wins always terminates in a decision"
        )

    return rules
