from __future__ import annotations

from fastapi.testclient import TestClient

from app.db.models_audit import AuditLogEntry
from app.db.session import SessionLocal

EXPECTED_EVENT_TYPES = [
    "run_created",
    "node_started",  # scan
    "node_completed",  # scan
    "node_started",  # evaluate
    "node_completed",  # evaluate
    "node_started",  # policy_check
    "policy_evaluated",
    "node_completed",  # policy_check
    "node_started",  # apply_patch
    "patch_applied",
    "node_completed",  # apply_patch
    "node_started",  # test_run
    "test_skipped",  # no patch_diff/repo_path on this run, so patch_applied=False
    "node_completed",  # test_run
    "node_started",  # risk_score
    "risk_scored",
    "node_completed",  # risk_score
    "node_started",  # decide
    "decision_evaluated",
    "node_completed",  # decide
    "run_completed",
]


def test_run_produces_verifiable_audit_log_and_detects_tampering(client: TestClient) -> None:
    # 1. Create a run.
    create_resp = client.post("/api/runs", json={"patch_source": "cursor"})
    assert create_resp.status_code == 201
    run_id = create_resp.json()["run_id"]

    # 2. Fetch the audit log.
    audit_resp = client.get(f"/api/runs/{run_id}/audit")
    assert audit_resp.status_code == 200
    entries = audit_resp.json()

    # 3. Exactly 21 entries, in the expected order.
    assert len(entries) == 21
    assert [e["event_type"] for e in entries] == EXPECTED_EVENT_TYPES
    assert [e["id"] for e in entries] == sorted(e["id"] for e in entries)

    # 4. Chain verifies clean.
    verify_resp = client.post(f"/api/runs/{run_id}/audit/verify")
    assert verify_resp.status_code == 200
    assert verify_resp.json() == {"valid": True, "first_bad_entry_id": None}

    # 5. Tamper directly in the database, then verify again.
    tampered_id = entries[2]["id"]  # first node_completed entry
    with SessionLocal() as session:
        row = session.get(AuditLogEntry, tampered_id)
        row.payload_json = {"node": "tampered"}
        session.commit()

    verify_resp_after = client.post(f"/api/runs/{run_id}/audit/verify")
    assert verify_resp_after.status_code == 200
    body = verify_resp_after.json()
    assert body["valid"] is False
    assert body["first_bad_entry_id"] == tampered_id
