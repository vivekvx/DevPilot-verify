# Architecture

## Durable state

Agentrail's pipeline is a LangGraph `StateGraph` (`backend/app/graph/pipeline.py`)
compiled once at startup and stored on `app.state.graph`. Each run is a
LangGraph thread, keyed by a `run_id` generated when the run is created and
passed as `configurable={"thread_id": run_id}` on every `invoke()` /
`get_state()` call. The thread_id is the only handle needed to look up,
inspect, or continue a run later — nothing about run progress lives in
process memory.

When `CHECKPOINT_ENABLED=true`, state is persisted with LangGraph's
`PostgresSaver` (`langgraph-checkpoint-postgres`), backed by a `psycopg_pool.
ConnectionPool` opened at startup and closed at shutdown
(`backend/app/main.py`, `lifespan`). `PostgresSaver.setup()` runs once at
startup and creates its own checkpoint tables — Agentrail's application code
never reads or writes them directly. If `CHECKPOINT_ENABLED` is false or
`POSTGRES_URL` is unset, `app.state.checkpointer` is `None` and the graph
runs with no persistence: a crash mid-run loses that run's state, which is
why checkpointing is required (and enforced at config-validation time) in
production.

`POST /api/runs/{run_id}/resume` reads the latest checkpoint for that
thread_id and calls `graph.invoke(None, config=...)`. LangGraph resumes
exactly where the last completed node left off — no replay of earlier
nodes, no re-derivation of state. This is what lets a crashed backend
process restart, reattach to a Postgres-backed checkpointer, and finish
runs that were in flight when it died (see
`backend/tests/test_checkpoint_resume.py`).
