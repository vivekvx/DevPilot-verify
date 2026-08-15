# Agentrail Production Plan

## 1. Thesis

Agentrail is a verification gate for AI-generated code patches. It does not compete with Cursor, Claude Code, or Devin. It sits in front of them. It accepts a patch from any source, runs deterministic checks, and produces an approve or block decision with a full audit trail.

The core pattern: deterministic enforcement before any write to a real system. This matches the pattern used in MandateCheck (payment firewall) and Vaultd (credential daemon). Agentrail applies the same pattern to source code.

## 2. Build Order

Build in this order. Do not reorder. Each phase depends on the previous one.

### Phase 1: Durable checkpointing (1-2 days)

- Replace in-memory LangGraph state with PostgresSaver.
- Add a `resume_run` endpoint that continues a run from the last checkpoint.
- Add a `run_status` endpoint that reports current phase and checkpoint ID.
- Test: kill the backend mid-run, restart, call resume_run, confirm the run completes.

### Phase 2: Immutable audit log (1 weekend)

- Create a PostgreSQL table `audit_log` with columns: id, run_id, timestamp, event_type, payload_json, prev_hash, entry_hash.
- Compute entry_hash as SHA-256 of (timestamp + event_type + payload_json + prev_hash).
- Write one entry for every decision: scan start, evidence collected, patch generated, policy evaluated, human decision, test result, risk score.
- Add a `verify_chain` endpoint that walks the log and confirms every entry_hash matches.
- Expose the audit log to the frontend for a given run_id.

### Phase 3: Policy-as-code layer (3-5 days)

- Create `policies/default.yaml` with rules in this shape:
  - id, description, condition, action (block or warn), severity
- Load policies at startup.
- Evaluate every patch against every policy before the approval gate.
- Log every rule hit to the audit log.
- Ship at least these default rules:
  - Block patches that write to `.env`, `secrets/`, or `*.key` files.
  - Block patches larger than 500 lines without a force flag.
  - Warn on patches that touch `migrations/` or CI config files.
- Expose policy evaluation results to the frontend.

### Phase 4: External patch ingestion (2-3 days)

- Add a `POST /runs/verify_patch` endpoint that accepts:
  - A unified diff (raw text or file)
  - A repo path
  - A source label (for example: "cursor", "claude-code", "manual")
- Run the existing evidence, policy, test, and risk pipeline against the external patch.
- Skip the fix-generation step. The patch already exists.
- Return the same decision object as an internal run.

### Phase 5: Expanded evaluation (2-3 days)

- Pull 20-30 tasks from SWE-bench Lite.
- Run Agentrail against each in verify_patch mode.
- Report pass rate, false approval rate, false rejection rate.
- Write results to `docs/EVAL_REPORT.md`.

### Phase 6: Test execution, risk scoring, and decision layer (4-6 days)

Adds three new pipeline stages — test execution, risk scoring, and
decision synthesis via a new decision policy layer — replacing the
placeholder `decide` node with a real, rule-driven final decision. Ships
in two commit-ready parts.

**Part A ends after:** test execution (patch application in a temp
directory + sandboxed test-command execution) lands with its own tests.
**Part B ends after:** risk scoring, the decision layer, and final
documentation land.

New pipeline shape:

```
scan -> evaluate -> policy_check -> apply_patch -> test_run -> risk_score -> decide
```

New `RunState` fields:
- `patch_applied: bool`
- `test_command: str`
- `test_result: dict` — `{exit_code, stdout, stderr, duration_seconds}`
- `risk_score: int` (0-100)
- `risk_band: Literal["low", "medium", "high"]`
- `risk_factors: list[dict]`
- `final_decision: Literal["approved", "requires_review", "blocked"]`

New configuration surfaces:
- `AGENTRAIL_ALLOWED_TEST_COMMANDS` — fail-closed allowlist of test-runner
  program names (argv[0] only), same pattern as
  `AGENTRAIL_ALLOWED_REPO_ROOTS`.
- `backend/policies/risk.yaml` — weighted risk-scoring config (policy
  hits, test outcome, patch size, sensitive paths).
- `backend/policies/decision.yaml` — ordered, first-match-wins rules
  mapping run state to a final decision.

Non-goals for this phase:
- No container sandboxing of test execution (host subprocess only,
  allowlisted commands, timeouts). Container/VM isolation is Phase 7 or
  later.
- No cloud or remote test execution.
- No automatic test-command inference from the repo. The caller supplies
  `test_command` explicitly.

## 3. Frontend Requirements

The frontend must show the user what the backend is doing, in real time, without hiding any step. A user must be able to answer these three questions from the UI alone:

1. What is the agent doing right now?
2. Why did the agent approve or block this patch?
3. Can I trust this decision was not tampered with?

### 3.1 Live pipeline view

- Show each pipeline stage as a row: scan, search, evidence, root cause, fix strategy, patch preview, policy check, approval gate, test run, verification, risk score, PR draft.
- Each row has a state: pending, running, complete, failed, skipped.
- Each row shows its duration and its checkpoint ID.
- Stream state changes over WebSocket. Do not poll.

### 3.2 Evidence panel

- For every claim the agent makes, show the file, the line range, and the exact code snippet.
- No claim without a source. If the agent has no evidence, show "no evidence" in red.

### 3.3 Policy panel

- List every policy rule that was evaluated for this run.
- Show which rules passed, which rules warned, which rules blocked.
- For every block or warn, show the exact lines in the patch that triggered the rule.

### 3.4 Audit log viewer

- Show the full audit log for a run as a scrollable timeline.
- For each entry, show: timestamp, event type, payload, entry hash, previous hash.
- Add a "Verify chain" button that calls the verify_chain endpoint and shows a green check or red cross.

### 3.5 Patch source badge

- On every run, show where the patch came from: "Generated by Agentrail" or "Ingested from cursor" or "Ingested from claude-code" or "Manual upload".

### 3.6 Design constraints

- No marketing copy. No hero text. No emoji.
- Use a single monospace font for all technical content (diffs, hashes, log entries).
- Use color only for state: green for pass, yellow for warn, red for block, gray for pending.
- Every technical value must be copyable with one click (hashes, IDs, file paths, commands).

## 4. Non-Goals

Do not build these in this phase. Reject any suggestion to add them.

- Autonomous merging.
- Multi-user auth and teams.
- Cloud-hosted SaaS.
- A separate mobile app.
- Custom LLM training.
- A chat interface.

## 5. Definition of Done

Agentrail is production-ready when all of the following are true:

- A user can submit a patch from Cursor or Claude Code and get a decision in under 60 seconds.
- The backend survives a mid-run crash and resumes cleanly.
- Every decision is recorded in the audit log with a valid hash chain.
- The frontend shows every pipeline stage in real time.
- The SWE-bench Lite pass rate is published in the README.
- The default policy set blocks all patches that write to secret files.
