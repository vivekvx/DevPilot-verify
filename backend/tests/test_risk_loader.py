from __future__ import annotations

from pathlib import Path

import pytest

from app.risk.loader import RiskFileError, load_risk_config

VALID_YAML = """\
weights:
  policy_hit_block: 40
  policy_hit_warn: 15
  test_failed: 30
  test_timed_out: 20
patch_size:
  threshold_lines: 100
  points_per_10_lines_over: 2
  max_points: 20
sensitive_paths:
  - pattern: "\\\\.env$"
    points: 25
    description: "touches a .env file"
bands:
  low_max: 39
  medium_max: 69
"""


def test_load_real_risk_yaml() -> None:
    config = load_risk_config("backend/policies/risk.yaml")
    assert config.weights.policy_hit_block > 0
    assert config.bands.low_max < config.bands.medium_max


def test_load_valid_yaml(tmp_path: Path) -> None:
    p = tmp_path / "risk.yaml"
    p.write_text(VALID_YAML)
    config = load_risk_config(str(p))
    assert config.weights.test_failed == 30
    assert len(config.sensitive_paths) == 1


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(RiskFileError):
        load_risk_config(str(tmp_path / "does_not_exist.yaml"))


def test_malformed_yaml_raises(tmp_path: Path) -> None:
    p = tmp_path / "risk.yaml"
    p.write_text("not: valid: yaml: [")
    with pytest.raises(RiskFileError):
        load_risk_config(str(p))


def test_missing_required_field_raises(tmp_path: Path) -> None:
    p = tmp_path / "risk.yaml"
    p.write_text("weights:\n  policy_hit_block: 1\n")
    with pytest.raises(RiskFileError):
        load_risk_config(str(p))
