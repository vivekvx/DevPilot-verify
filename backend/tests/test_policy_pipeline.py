from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import Base, engine
from app.main import app

ENV_TOUCHING_DIFF = "diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n+SECRET=leaked"
CLEAN_DIFF = "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ b/src/app.py\n+x = 1"


@pytest.fixture()
def checkpointed_client():
    """A TestClient with real Postgres checkpointing enabled, so GET /status works.

    The shared `client` fixture in conftest.py runs with checkpointing disabled
    (the default), under which /status is intentionally unavailable (503) —
    see routes_runs.py's _get_state_or_404. This test needs /status, so it
    scopes CHECKPOINT_ENABLED/POSTGRES_URL to just this test and restores the
    cached settings afterward so it doesn't leak into other tests.
    """
    # Feeds psycopg_pool.ConnectionPool directly (main.py's lifespan), which
    # expects a plain libpq-style URL — not the "+psycopg" SQLAlchemy dialect
    # form used elsewhere for create_engine().
    postgres_url = os.getenv("TEST_POSTGRES_URL", "postgresql://localhost:5432/agentrail_dev")
    os.environ["CHECKPOINT_ENABLED"] = "true"
    os.environ["POSTGRES_URL"] = postgres_url
    get_settings.cache_clear()

    try:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        try:
            with TestClient(app) as test_client:
                yield test_client
        except Exception as exc:  # pragma: no cover - environment-dependent
            pytest.skip(f"local Postgres not reachable at {postgres_url}: {exc}")
        Base.metadata.drop_all(bind=engine)
    finally:
        os.environ.pop("CHECKPOINT_ENABLED", None)
        os.environ.pop("POSTGRES_URL", None)
        get_settings.cache_clear()


def test_policy_decision_visible_in_status_and_audit_log(checkpointed_client: TestClient) -> None:
    # 1. Create a run with a patch_diff that touches .env.
    create_resp = checkpointed_client.post(
        "/api/runs", json={"patch_source": "cursor", "patch_diff": ENV_TOUCHING_DIFF}
    )
    assert create_resp.status_code == 201
    run_id = create_resp.json()["run_id"]

    # 2. Fetch status, assert blocked with the block-secret-files hit.
    status_resp = checkpointed_client.get(f"/api/runs/{run_id}/status")
    assert status_resp.status_code == 200
    state = status_resp.json()["state"]
    assert state["policy_decision"] == "blocked"
    rule_ids = [h["rule_id"] for h in state["policy_hits"]]
    assert "block-secret-files" in rule_ids

    # 3. Fetch the audit log, assert a policy_evaluated entry with correct hits.
    audit_resp = checkpointed_client.get(f"/api/runs/{run_id}/audit")
    assert audit_resp.status_code == 200
    policy_entries = [e for e in audit_resp.json() if e["event_type"] == "policy_evaluated"]
    assert len(policy_entries) == 1
    assert policy_entries[0]["payload_json"]["decision"] == "blocked"
    logged_rule_ids = [h["rule_id"] for h in policy_entries[0]["payload_json"]["hits"]]
    assert "block-secret-files" in logged_rule_ids

    # 4. Create a second run with a clean patch_diff.
    clean_resp = checkpointed_client.post(
        "/api/runs", json={"patch_source": "cursor", "patch_diff": CLEAN_DIFF}
    )
    assert clean_resp.status_code == 201
    clean_run_id = clean_resp.json()["run_id"]

    # 5. policy_decision is "clean" and policy_hits is empty.
    clean_status_resp = checkpointed_client.get(f"/api/runs/{clean_run_id}/status")
    assert clean_status_resp.status_code == 200
    clean_state = clean_status_resp.json()["state"]
    assert clean_state["policy_decision"] == "clean"
    assert clean_state["policy_hits"] == []
