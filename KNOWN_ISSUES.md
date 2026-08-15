# Known Issues

## Checkpointing disabled by default breaks status/resume

GET /runs/{run_id}/status and POST /runs/{run_id}/resume return 503 when
CHECKPOINT_ENABLED=false, which is the default dev setting. There is no
checkpoint to read without a Postgres-backed checkpointer. Introduced in
Phase 1, surfaced in Phase 3.

Fix options: (a) default CHECKPOINT_ENABLED=true in dev with a bundled
SQLite-compatible checkpointer if LangGraph supports one, or (b) require
Postgres in all environments and update the quickstart accordingly.

Not addressed as of Phase 3. Revisit before calling the project
production-ready.

## test_result is null until Part B of Phase 6 lands

`GET /runs/{id}/status` now includes `test_result` (Phase 6 Part A), but
nothing in the pipeline yet consumes it — `decide` is still the Phase
1-5 placeholder node and doesn't look at test outcome at all. A failing
test currently has no effect on the run's outcome.

This is intentional and transient: Part B of Phase 6 (risk scoring +
decision layer) replaces the placeholder `decide` node with logic that
reads `test_result.exit_code` into the final decision. Until then,
`test_result` is populated and visible but not yet load-bearing.

## Temp-dir cleanup registry is process-local

`apply_patch`'s temp repo dir is cleaned up via a process-local registry
(`backend/app/exec/cleanup.py`): `apply_patch` calls `register_cleanup(run_id,
cleanup_fn)`, and `_create_and_run`'s `finally` block calls
`run_cleanup(run_id)`. Both happen in the same process, in memory — nothing
about a pending cleanup is persisted.

If the backend process restarts (crash, deploy, `Ctrl-C`) between
`apply_patch` registering the cleanup and `run_cleanup` firing, the
registration is lost along with the rest of process memory, and the temp
dir under the OS temp root is never removed. This is the same category of
gap as the pre-existing "unhandled exception between apply_patch returning
and the next checkpoint write" case documented in ARCHITECTURE.md.

Acceptable limitation for Phase 6. A durable cleanup queue (e.g. a DB table
of pending temp dirs, swept on startup) is a follow-up, not required for
Part A or Part B.
