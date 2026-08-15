from __future__ import annotations

import os
import uuid

import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from app.db.session import Base, SessionLocal, engine
from app.graph.pipeline import build_graph

POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "postgresql://localhost:5432/agentrail_dev")


def _make_pool() -> ConnectionPool:
    try:
        pool = ConnectionPool(
            POSTGRES_URL, min_size=1, max_size=5, open=True, kwargs={"autocommit": True}
        )
        pool.wait(timeout=2)
        return pool
    except Exception as exc:  # pragma: no cover - environment-dependent
        pytest.skip(f"local Postgres not reachable at {POSTGRES_URL}: {exc}")


def test_run_survives_simulated_crash_and_resumes_to_completion() -> None:
    Base.metadata.create_all(bind=engine)  # audit_log — nodes write audit entries too
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    # 1. Start a run, but interrupt after the first node — this is the
    # in-flight state a real process crash would leave behind.
    pool = _make_pool()
    saver = PostgresSaver(pool)
    saver.setup()
    graph = build_graph(saver, SessionLocal, interrupt_after=["scan"])

    initial_state = {
        "run_id": thread_id,
        "phase": "pending",
        "patch_source": "manual",
        "patch_diff": None,
        "notes": [],
    }
    graph.invoke(initial_state, config=config)

    # 2. Read the checkpoint after the first node ran.
    snapshot = graph.get_state(config)
    assert snapshot.values["phase"] == "scan"
    assert snapshot.values["notes"] == ["scan complete"]

    pool.close()

    # 3. Simulate a crash: rebuild the graph and checkpointer from scratch,
    # fresh instances, same POSTGRES_URL — nothing carried over in memory.
    pool2 = _make_pool()
    saver2 = PostgresSaver(pool2)
    saver2.setup()
    graph2 = build_graph(saver2, SessionLocal)  # no interrupt this time — run to completion

    # 4. Resume on the same run_id.
    result = graph2.invoke(None, config=config)

    # 5. The run completes with notes from all three nodes.
    assert result["phase"] == "decide"
    assert result["notes"] == [
        "scan complete",
        "evaluate complete",
        "policy_check complete",
        "apply_patch complete",
        "test_run complete",
        "risk_score complete",
        "decide complete",
    ]

    pool2.close()
