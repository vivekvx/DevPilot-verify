from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import Base, engine
from app.graph.pipeline import _test_outcome
from app.main import app

CLEAN_PATCH = """\
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +1,2 @@
 x = 1
+y = 2
"""

SECRET_PATCH = """\
diff --git a/.env b/.env
--- /dev/null
+++ b/.env
@@ -0,0 +1 @@
+API_KEY=hardcoded
"""


@pytest.fixture()
def source_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n")
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_trivial.py").write_text("def test_trivial():\n    assert True\n")
    (tests_dir / "test_trivial_fail.py").write_text("def test_fail():\n    assert False\n")
    return repo


@pytest.fixture()
def exec_client(tmp_path):
    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(tmp_path)
    os.environ["AGENTRAIL_ALLOWED_TEST_COMMANDS"] = "pytest,python"
    get_settings.cache_clear()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=engine)

    os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
    os.environ.pop("AGENTRAIL_ALLOWED_TEST_COMMANDS", None)
    get_settings.cache_clear()


def test_test_outcome_missing_test_result_does_not_crash() -> None:
    # The context builder for `decide` reads state.get("test_result"), which
    # is None whenever apply_patch failed or no test_command was supplied —
    # a missing intermediate field, not a missing leaf. _test_outcome must
    # handle that directly (test_result.get(...) is never called on None)
    # rather than assuming test_result is always a populated dict.
    assert _test_outcome(None) == "not_run"


def test_test_outcome_all_result_shapes() -> None:
    assert _test_outcome({"exit_code": 0, "timed_out": False}) == "passed"
    assert _test_outcome({"exit_code": 1, "timed_out": False}) == "failed"
    assert _test_outcome({"exit_code": None, "timed_out": True}) == "timed_out"
    # exit_code None + not timed_out: command rejected by the allowlist, or
    # an empty command string.
    assert _test_outcome({"exit_code": None, "timed_out": False}) == "rejected"


def test_clean_patch_passing_test_is_approved(
    exec_client: TestClient, source_repo: Path
) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial.py",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["policy_decision"] == "clean"
    assert state["risk_band"] == "low"
    assert state["final_decision"] == "approved"


def test_secret_file_patch_is_blocked_via_policy_layer(
    exec_client: TestClient, source_repo: Path
) -> None:
    # Uses the real backend/policies/default.yaml block-secret-files rule
    # (patch touches .env) AND the real decision.yaml's
    # block-on-policy-block rule — end-to-end, no mocking.
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": SECRET_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["policy_decision"] == "blocked"
    assert state["final_decision"] == "blocked"

    run_id = resp.json()["run_id"]
    audit = exec_client.get(f"/api/runs/{run_id}/audit").json()
    decision_entry = next(e for e in audit if e["event_type"] == "decision_evaluated")
    assert decision_entry["payload_json"]["matched_rule_id"] == "block-on-policy-block"


def test_failing_test_is_blocked_via_test_outcome(
    exec_client: TestClient, source_repo: Path
) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial_fail.py",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["policy_decision"] == "clean"  # policy layer doesn't see test outcomes
    assert state["final_decision"] == "blocked"

    run_id = resp.json()["run_id"]
    audit = exec_client.get(f"/api/runs/{run_id}/audit").json()
    decision_entry = next(e for e in audit if e["event_type"] == "decision_evaluated")
    assert decision_entry["payload_json"]["matched_rule_id"] == "block-on-test-failure"


def test_risk_score_and_factors_present_on_response(
    exec_client: TestClient, source_repo: Path
) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial.py",
        },
    )
    state = resp.json()["state"]
    assert isinstance(state["risk_score"], int)
    assert 0 <= state["risk_score"] <= 100
    assert state["risk_band"] in ("low", "medium", "high")
    assert isinstance(state["risk_factors"], list)


def test_decision_rules_endpoint_lists_ordered_rules_ending_in_catch_all(
    exec_client: TestClient,
) -> None:
    resp = exec_client.get("/decision_rules")
    assert resp.status_code == 200
    rules = resp.json()
    assert len(rules) > 0
    assert rules[0]["id"] == "block-on-policy-block"
    assert rules[-1]["id"] == "default-approve"
    assert rules[-1]["when"] == {}
