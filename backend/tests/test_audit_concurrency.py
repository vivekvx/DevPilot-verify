from __future__ import annotations

import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.audit.chain import append_audit_entry, verify_chain
from app.db.session import Base

POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "postgresql+psycopg://localhost:5432/agentrail_dev")


def _make_session_factory():
    try:
        engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
        with engine.connect():
            pass
    except Exception as exc:  # pragma: no cover - environment-dependent
        pytest.skip(f"local Postgres not reachable at {POSTGRES_URL}: {exc}")

    if engine.dialect.name != "postgresql":
        pytest.skip("race only exists on Postgres")

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)


def test_concurrent_writes_to_same_run_id_produce_a_valid_chain() -> None:
    session_factory = _make_session_factory()
    run_id = str(uuid.uuid4())
    errors: list[Exception] = []

    def worker() -> None:
        try:
            for _ in range(10):
                with session_factory() as session:
                    append_audit_entry(session, run_id, "node_started", {"node": "scan"})
                    session.commit()
        except Exception as exc:  # pragma: no cover - only on real failure
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors

    with session_factory() as session:
        ok, bad_id = verify_chain(session, run_id)
    assert ok is True, f"chain broke at entry {bad_id}"
