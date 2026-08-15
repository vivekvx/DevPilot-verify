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

## Audit log

Every decision Agentrail's pipeline makes is recorded in an `audit_log`
table (`backend/app/db/models_audit.py`) as an append-only, hash-chained
sequence of rows, one per run event (`run_created`, `node_started`,
`node_completed`, `human_decision`, `run_completed`, `run_failed`). Each
row stores its `run_id`, a timezone-aware `timestamp`, an `event_type`, a
`payload_json` blob for that event's structured data, the `prev_hash` of
the previous entry for that run, and its own `entry_hash`.

`entry_hash` is a sha256 hex digest (`backend/app/audit/chain.py`,
`compute_entry_hash`) of
`f"{timestamp_iso}|{event_type}|{payload_str}|{prev_hash}"`, where
`timestamp_iso` is ISO 8601 with microsecond precision and `payload_str`
is `json.dumps(payload_json, sort_keys=True, separators=(",", ":"),
default=str)` — deterministic regardless of dict key order or which
process wrote the entry. Every write goes through
`append_audit_entry(session, run_id, event_type, payload)`, which reads
the most recent entry for that `run_id` (or the zero hash, `"0" * 64`, if
none exists yet) as `prev_hash` before computing the new `entry_hash`.
This chains each run's entries together the same way a blockchain chains
blocks — tampering with any entry's stored fields, or its `prev_hash`,
makes its recomputed `entry_hash` diverge from what was originally
written, and breaks the chain for every entry after it.

`POST /api/runs/{run_id}/audit/verify` calls `verify_chain(session,
run_id)`, which walks a run's entries in `id` order, recomputes each
entry's expected hash from its stored fields, and confirms it matches
both the stored `entry_hash` and the previous entry's `entry_hash` (as
`prev_hash`). It returns `{"valid": true}` on a clean chain, or
`{"valid": false, "first_bad_entry_id": <id>}` pointing at the first
entry where the chain breaks — the entry that was tampered with, not
necessarily the last one written. `GET /api/runs/{run_id}/audit` exposes
the full ordered entry list (id, timestamp, event_type, payload_json,
prev_hash, entry_hash) for a run so the frontend can render it directly.

## Policy evaluation

Policy is data, not code: rules live in `backend/policies/default.yaml`
(path configurable via `POLICY_FILE_PATH`), loaded once at startup by
`load_policies()` (`backend/app/policy/loader.py`) into Pydantic
`PolicyRule` models and stored on `app.state.policies`. A malformed
policy file raises `PolicyFileError` with a readable message instead of
a raw YAML/Pydantic traceback, so a bad edit to the policy file fails
loudly at startup rather than silently.

This phase supports exactly two match types, deliberately not a general
rule DSL:

- `file_path` — a list of regex patterns checked against every file path
  touched by the patch's diff (via `parse_diff_files`, which reads
  unified-diff `+++ b/<path>` / `--- a/<path>` headers).
- `patch_size` — a `max_lines` threshold checked against the diff's
  total added+removed line count (`count_diff_lines`).

`evaluate_policies(policies, patch_diff)` (`backend/app/policy/evaluator.py`)
runs every rule against the diff and returns a list of hits (rule_id,
description, action, severity, and either `matched_files` or
`matched_size`). `decide_from_hits(hits)` reduces those hits to a single
decision: `"blocked"` if any hit is a `block` rule, else `"warned"` if
any hit is a `warn` rule, else `"clean"` — block always wins over warn.

In the pipeline, a `policy_check` node sits between `evaluate` and
`decide` (`scan -> evaluate -> policy_check -> decide`). It stores the
hits and decision on the run's state (`policy_hits`, `policy_decision`)
and writes one `policy_evaluated` audit entry per run — with payload
`{"hits": [...], "decision": ...}` — even when there are zero hits, so
"nothing matched" is as much a recorded decision as a block. As of this
phase, a `blocked` decision is recorded but does not halt the graph: the
approval gate that would act on it is a separate, not-yet-built pipeline
stage (see PLAN.md section 3.1's stage list, `policy check` then
`approval gate`).

## Patch ingestion

There are two entry points into the same pipeline, both building the same
`RunState` and calling `graph.invoke()` through a shared internal helper
(`_create_and_run` in `backend/app/api/routes_runs.py`):

- `POST /api/runs` — the original entry point. `patch_source` defaults to
  `"manual"` and `patch_diff` is optional, for runs created without an
  external patch already in hand.
- `POST /api/runs/verify_patch` — external patch ingestion (Phase 4). Takes
  a required `patch_diff`, a `repo_path` (validated to exist and be a
  directory, and checked against `AGENTRAIL_ALLOWED_REPO_ROOTS` — a 400 or
  403 otherwise), a `source` (`cursor`, `claude-code`, `copilot`, `manual`,
  or `other`), an optional `description`, and an optional `test_command`
  (Phase 6). `repo_path` and `description` are also folded into the
  `run_created` audit entry's payload alongside `patch_source` and
  `has_diff`.

Both endpoints run the same pipeline against `patch_diff` (and, since
Phase 6, `repo_path`/`test_command` — see "Test execution" below) and
return the same final state shape (`RunResponse`); `verify_patch`'s
response additionally echoes `source` and `repo_path` for caller
convenience. No fix-generation stage was added for external patches —
Phase 4 is deliberately scoped to accepting an already-existing diff, not
generating one (see PLAN.md section 2, Phase 4: "Skip the fix-generation
step. The patch already exists.").

## Test execution

Phase 6 adds two nodes between `policy_check` and `decide` (see "Risk
scoring and the decision layer" below for the other two Phase 6 nodes):
`scan -> evaluate -> policy_check -> apply_patch -> test_run -> risk_score -> decide`.

`apply_patch` (`backend/app/graph/pipeline.py`) reads `state.repo_path`
and `state.patch_diff` and calls `apply_patch_in_tempdir`
(`backend/app/exec/patcher.py`), which copies `repo_path` into a fresh
`mkdtemp()` directory (skipping `.git`) and applies the patch there with
`patch -p1`, falling back to `git apply` if `patch` isn't on the host.
Nothing is ever applied to the caller-supplied `repo_path` itself — only
to a disposable copy. On success, the temp repo's path is stored on
`state._temp_repo_path` (excluded from API responses via
`Field(exclude=True)` — it's a server-side filesystem path, not something
callers should see). On failure, `state.patch_applied` is `False` and
downstream nodes treat that as "nothing to test," not an error.

`test_run` calls `run_test_command` (`backend/app/exec/runner.py`) with
`state.test_command` against the temp repo, but only if `patch_applied`
is `True` and a `test_command` was supplied — otherwise it writes a
`test_skipped` audit entry with a reason and moves on. The command is
parsed with `shlex.split`, and its `argv[0]` (not the full string) is
checked against `AGENTRAIL_ALLOWED_TEST_COMMANDS` — fail-closed, same
pattern as `AGENTRAIL_ALLOWED_REPO_ROOTS`: an empty/unset allowlist
rejects every command. `subprocess.run` executes with `shell=False`, a
configurable timeout, and stdout/stderr each truncated to 10KB before
being stored on `state.test_result` and written to the `test_completed`
audit entry — full untruncated output is never persisted anywhere, which
is why there's no `/test_output` endpoint (there would be nothing extra
for it to return beyond what `/status` already has).

A failing test does not halt the pipeline — `test_run` records the result
and moves on; interpreting a nonzero exit code into a final decision is
the `decide` node's job (see below), not `test_run`'s.

Temp-dir cleanup goes through a process-local registry
(`backend/app/exec/cleanup.py`): `apply_patch` calls
`register_cleanup(run_id, cleanup_fn)` with the `cleanup_fn`
`apply_patch_in_tempdir` returned, and a `try/finally` around
`graph.invoke()` in `_create_and_run` (`backend/app/api/routes_runs.py`)
calls `run_cleanup(run_id)`, which pops and invokes it. This runs
regardless of which node the pipeline exits from, without needing a
dedicated graph node or a handle to `RunState` in the `finally` block. The
gap this doesn't cover: the registry is in-process memory, so a process
restart (crash, deploy) between `apply_patch` registering the cleanup and
`run_cleanup` firing leaks the temp dir (see KNOWN_ISSUES.md).

`apply_patch_in_tempdir` (`backend/app/exec/patcher.py`) also rejects, before
either `patch` or `git apply` runs, any diff whose target file resolves
outside `repo_dir` — reusing `parse_diff_files` and the same
`resolve()`/`.parents` containment check as `AGENTRAIL_ALLOWED_REPO_ROOTS`.
This is not redundant with `git apply`'s path checks: this host's `patch`
binary (BSD/Apple, not GNU) applies a `../escape.txt`-style hunk with no
error and writes outside `repo_dir`, so the pre-flight check is the actual
defense, not the external tool's own flags.

## Risk scoring and the decision layer

Phase 6 Part B replaces the placeholder `decide` node with two real
nodes: `risk_score` (computes a composite score from everything the
pipeline has learned so far) and `decide` (turns that plus the policy and
test outcomes into one of `approved`, `requires_review`, or `blocked`).

`risk_score` (`backend/app/risk/scorer.py`, `score_run`) combines four
independent, additive signals — policy hits, test outcome, patch size,
and sensitive paths — each weighted by `backend/policies/risk.yaml`
(loaded once at startup by `backend/app/risk/loader.py` into a
`RiskConfig`). The signals are deliberately independent rather than
mutually exclusive (e.g. a patch can score points for both a failed test
*and* touching a `.env` file), so the summed score is clamped to `[0,
100]` rather than assumed to already fit — that clamp is load-bearing,
not a defensive no-op. The score is then bucketed into `risk_band`
(`low`/`medium`/`high`) via `risk.yaml`'s `bands.low_max`/`medium_max`
thresholds. Both `risk_score` and `risk_band`, plus the list of
contributing `risk_factors`, are written to `RunState` and to a
`risk_scored` audit entry.

`decide` (`backend/app/decision/evaluator.py`, `evaluate_decision`)
builds a small context dict from run state —
`policy_decision` (`clean`/`warned`/`blocked`), `risk_band`
(`low`/`medium`/`high`), and `test_outcome` (`not_run`/`passed`/`failed`/
`timed_out`/`rejected`, derived from `test_result`) — and evaluates it
against `backend/policies/decision.yaml`'s ordered rule list (loaded by
`backend/app/decision/loader.py` into a `list[DecisionRule]`). Evaluation
is **first-match-wins**: the first rule whose `when` conditions all match
the context decides the run, and every rule after it is never consulted
— this is not "evaluate every rule and pick the most severe result." The
distinction is load-bearing: `decision.yaml` ends with a catch-all rule
(`when: {}`, matching everything, decision `approved`), and
`load_decision_rules` refuses to load a decision file whose last rule
isn't that catch-all — a run whose context matches an earlier `blocked`
rule *and* trivially matches the catch-all (every context does) must
still come out `blocked`. An evaluator that combined results instead of
stopping at the first match would let the catch-all's `approved` override
or contend with an earlier block, silently defaulting every run to
approved. `tests/test_decision_evaluator.py` asserts this directly: the
exact rule ordering `[block-on-policy-block, review-on-high-risk,
default-approve]` against a context matching both the first and the
catch-all rule must return `blocked`, not `approved`.

The matched rule's `decision` is written to `RunState.final_decision` and
to a `decision_evaluated` audit entry (which also records
`matched_rule_id` and the context that was evaluated, for auditability —
not just the outcome). `GET /decision_rules` exposes the loaded rule list
in evaluation order, ending in the catch-all, for the frontend's policy
panel.
