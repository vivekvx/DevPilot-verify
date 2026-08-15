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
