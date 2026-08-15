from __future__ import annotations

import pytest

from app.audit.chain import ZERO_HASH, append_audit_entry, compute_entry_hash, verify_chain
from app.db.models import utc_now
from app.db.session import Base, SessionLocal, engine


@pytest.fixture()
def db_session():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


def test_compute_entry_hash_is_deterministic() -> None:
    ts = utc_now()
    payload = {"b": 2, "a": 1}
    h1 = compute_entry_hash(ts, "run_created", payload, ZERO_HASH)
    h2 = compute_entry_hash(ts, "run_created", payload, ZERO_HASH)
    assert h1 == h2
    assert len(h1) == 64


def test_three_entry_chain_verifies_clean(db_session) -> None:
    run_id = "run-clean"
    append_audit_entry(db_session, run_id, "run_created", {"patch_source": "manual"})
    append_audit_entry(db_session, run_id, "node_started", {"node": "scan"})
    append_audit_entry(db_session, run_id, "node_completed", {"node": "scan", "phase": "scan"})
    db_session.commit()

    ok, bad_id = verify_chain(db_session, run_id)
    assert ok is True
    assert bad_id is None


def test_tampered_payload_breaks_chain_at_tampered_entry(db_session) -> None:
    run_id = "run-tamper-payload"
    e1 = append_audit_entry(db_session, run_id, "run_created", {"patch_source": "manual"})
    e2 = append_audit_entry(db_session, run_id, "node_started", {"node": "scan"})
    e3 = append_audit_entry(db_session, run_id, "node_completed", {"node": "scan"})
    db_session.commit()

    e2.payload_json = {"node": "tampered"}
    db_session.commit()

    ok, bad_id = verify_chain(db_session, run_id)
    assert ok is False
    assert bad_id == e2.id
    assert bad_id not in (e1.id, e3.id)


def test_tampered_prev_hash_breaks_chain_at_third_entry(db_session) -> None:
    run_id = "run-tamper-prev-hash"
    append_audit_entry(db_session, run_id, "run_created", {"patch_source": "manual"})
    append_audit_entry(db_session, run_id, "node_started", {"node": "scan"})
    e3 = append_audit_entry(db_session, run_id, "node_completed", {"node": "scan"})
    db_session.commit()

    e3.prev_hash = "f" * 64
    db_session.commit()

    ok, bad_id = verify_chain(db_session, run_id)
    assert ok is False
    assert bad_id == e3.id
