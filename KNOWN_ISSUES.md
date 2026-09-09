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

## Eval numbers predate Phase 6 and have not been rerun against it

`docs/EVAL_REPORT.md`'s 100% policy-accuracy result was measured against
the Phase 5 pipeline (`evaluate_policies` called directly), before test
execution, risk scoring, or the decision layer existed. It says nothing
about `final_decision` accuracy. The existing corpus
(`backend/app/evals/fixtures/gold_patches.jsonl`) has no runnable fixture
repos, so it can't be run through the full pipeline to produce a
meaningful Phase 6 number as-is — see the Phase 6 note in
`docs/EVAL_REPORT.md` section 1.

Not addressed as of Phase 6. A new eval corpus with runnable fixture
repos (working code + a real test command per case) is required before
`final_decision` accuracy can be reported.

## Phase 7 real-repo eval: fixtures landed, runner not yet

Phase 7 Part A adds an 8-repo manifest of real historical bug-fix
commits (`backend/app/evals/fixtures/real_repos.jsonl`), a repo-aware
`break_a_test` corruption function (`backend/app/evals/corruptions.py`),
and an idempotent fixture setup script
(`backend/app/evals/setup_real_repos.py`) that clones each repo,
extracts its gold patch, and builds a per-repo venv.

No `final_decision` accuracy numbers exist yet for this corpus — Part B
lands the full-pipeline runner (`real_repo_runner.py`) and the results.
Until then this is fixtures only, not a working eval.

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
