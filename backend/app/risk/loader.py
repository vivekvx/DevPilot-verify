from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError


class RiskWeights(BaseModel):
    policy_hit_block: int
    policy_hit_warn: int
    test_failed: int
    test_timed_out: int


class PatchSizeConfig(BaseModel):
    threshold_lines: int
    points_per_10_lines_over: int
    max_points: int


class SensitivePathRule(BaseModel):
    pattern: str
    points: int
    description: str


class RiskBands(BaseModel):
    low_max: int
    medium_max: int


class RiskConfig(BaseModel):
    weights: RiskWeights
    patch_size: PatchSizeConfig
    sensitive_paths: list[SensitivePathRule]
    bands: RiskBands


class RiskFileError(RuntimeError):
    """Raised when the risk config file is missing, malformed, or fails validation."""


def _resolve_path(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_file():
        return candidate

    # The app conventionally runs with cwd inside backend/, so a path
    # written relative to the repo root (e.g. "backend/policies/x.yaml")
    # won't resolve from there. Fall back to resolving relative to the
    # backend/ directory (two levels up from this file: risk/ -> app/).
    backend_dir = Path(__file__).resolve().parents[2]
    fallback = (
        backend_dir / Path(path).relative_to("backend")
        if path.startswith("backend/")
        else backend_dir / path
    )
    if fallback.is_file():
        return fallback

    return candidate


def default_risk_config() -> RiskConfig:
    """An all-zero-weight config: every score is 0, every band is "low".

    Used when build_graph() isn't given a risk_config (tests that don't
    care about risk scoring, e.g. checkpoint-resume tests exercising the
    pipeline shape). Production always loads the real backend/policies/risk.yaml
    via app.main's lifespan.
    """
    return RiskConfig(
        weights=RiskWeights(
            policy_hit_block=0, policy_hit_warn=0, test_failed=0, test_timed_out=0
        ),
        patch_size=PatchSizeConfig(
            threshold_lines=10**9, points_per_10_lines_over=0, max_points=0
        ),
        sensitive_paths=[],
        bands=RiskBands(low_max=100, medium_max=100),
    )


def load_risk_config(path: str) -> RiskConfig:
    resolved = _resolve_path(path)

    try:
        raw_text = resolved.read_text()
    except OSError as exc:
        raise RiskFileError(f"could not read risk config file {path!r}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise RiskFileError(f"risk config file {path!r} is not valid YAML: {exc}") from exc

    if not isinstance(raw, dict):
        raise RiskFileError(f"risk config file {path!r} must be a mapping")

    try:
        return RiskConfig.model_validate(raw)
    except ValidationError as exc:
        raise RiskFileError(f"risk config file {path!r} failed validation: {exc}") from exc
