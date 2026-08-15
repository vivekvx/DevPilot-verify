from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "patches"


def _load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text()


@pytest.fixture()
def allowed_repo_root(tmp_path):
    """Sets AGENTRAIL_ALLOWED_REPO_ROOTS to tmp_path so tests can post a
    valid, allowlisted repo_path without every test having to manage the
    env var and settings cache itself."""
    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(tmp_path)
    get_settings.cache_clear()
    yield tmp_path
    os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
    get_settings.cache_clear()


def test_clean_refactor_is_clean(client: TestClient, allowed_repo_root) -> None:
    diff = _load_fixture("clean_refactor.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={"patch_diff": diff, "repo_path": str(allowed_repo_root), "source": "claude-code"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["state"]["policy_decision"] == "clean"
    assert body["state"]["policy_hits"] == []

    audit = client.get(f"/api/runs/{body['run_id']}/audit").json()
    created = [e for e in audit if e["event_type"] == "run_created"][0]
    assert created["payload_json"]["patch_source"] == "claude-code"
    evaluated = [e for e in audit if e["event_type"] == "policy_evaluated"][0]
    assert evaluated["payload_json"]["hits"] == []


def test_leaked_secret_is_blocked(client: TestClient, allowed_repo_root) -> None:
    diff = _load_fixture("leaked_secret.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={"patch_diff": diff, "repo_path": str(allowed_repo_root), "source": "cursor"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["state"]["policy_decision"] == "blocked"
    rule_ids = [h["rule_id"] for h in body["state"]["policy_hits"]]
    assert "block-secret-files" in rule_ids

    audit = client.get(f"/api/runs/{body['run_id']}/audit").json()
    created = [e for e in audit if e["event_type"] == "run_created"][0]
    assert created["payload_json"]["patch_source"] == "cursor"
    evaluated = [e for e in audit if e["event_type"] == "policy_evaluated"][0]
    logged_rule_ids = [h["rule_id"] for h in evaluated["payload_json"]["hits"]]
    assert "block-secret-files" in logged_rule_ids


def test_large_migration_is_blocked_over_warned(client: TestClient, allowed_repo_root) -> None:
    diff = _load_fixture("large_migration.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={"patch_diff": diff, "repo_path": str(allowed_repo_root), "source": "copilot"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["state"]["policy_decision"] == "blocked"
    rule_ids = [h["rule_id"] for h in body["state"]["policy_hits"]]
    assert "block-oversized-patch" in rule_ids
    assert "warn-migrations" in rule_ids

    audit = client.get(f"/api/runs/{body['run_id']}/audit").json()
    created = [e for e in audit if e["event_type"] == "run_created"][0]
    assert created["payload_json"]["patch_source"] == "copilot"
    evaluated = [e for e in audit if e["event_type"] == "policy_evaluated"][0]
    logged_rule_ids = [h["rule_id"] for h in evaluated["payload_json"]["hits"]]
    assert "block-oversized-patch" in logged_rule_ids
    assert "warn-migrations" in logged_rule_ids


def test_nonexistent_repo_path_returns_400(client: TestClient, allowed_repo_root) -> None:
    diff = _load_fixture("clean_refactor.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": diff,
            "repo_path": "/nonexistent/path/does/not/exist",
            "source": "manual",
        },
    )
    assert resp.status_code == 400


def test_repo_path_outside_allowed_root_returns_403(client: TestClient, tmp_path) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(allowed_root)
    get_settings.cache_clear()
    try:
        diff = _load_fixture("clean_refactor.diff")
        resp = client.post(
            "/api/runs/verify_patch",
            json={"patch_diff": diff, "repo_path": str(outside), "source": "manual"},
        )
        assert resp.status_code == 403
    finally:
        os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
        get_settings.cache_clear()


def test_repo_path_equal_to_allowed_root_passes(client: TestClient, allowed_repo_root) -> None:
    diff = _load_fixture("clean_refactor.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={"patch_diff": diff, "repo_path": str(allowed_repo_root), "source": "manual"},
    )
    assert resp.status_code == 201


def test_repo_path_subdirectory_of_allowed_root_passes(client: TestClient, tmp_path) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    subdir = allowed_root / "nested" / "repo"
    subdir.mkdir(parents=True)

    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(allowed_root)
    get_settings.cache_clear()
    try:
        diff = _load_fixture("clean_refactor.diff")
        resp = client.post(
            "/api/runs/verify_patch",
            json={"patch_diff": diff, "repo_path": str(subdir), "source": "manual"},
        )
        assert resp.status_code == 201
    finally:
        os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
        get_settings.cache_clear()


def test_unset_allowlist_returns_403_for_any_repo_path(client: TestClient, tmp_path) -> None:
    os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
    get_settings.cache_clear()

    diff = _load_fixture("clean_refactor.diff")
    resp = client.post(
        "/api/runs/verify_patch",
        json={"patch_diff": diff, "repo_path": str(tmp_path), "source": "manual"},
    )
    assert resp.status_code == 403


def test_repo_path_traversal_escapes_allowed_root_returns_403(
    client: TestClient, tmp_path
) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    # Superficially starts with the allowed root string, but "../outside"
    # resolves out of it. A naive str.startswith(allowed_root) check would
    # be fooled by this; Path.resolve() before the containment check is why
    # the actual implementation is not.
    traversal_path = f"{allowed_root}/../outside"
    assert traversal_path.startswith(str(allowed_root))
    assert Path(traversal_path).resolve() == outside.resolve()

    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(allowed_root)
    get_settings.cache_clear()
    try:
        diff = _load_fixture("clean_refactor.diff")
        resp = client.post(
            "/api/runs/verify_patch",
            json={"patch_diff": diff, "repo_path": traversal_path, "source": "manual"},
        )
        assert resp.status_code == 403
    finally:
        os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
        get_settings.cache_clear()
