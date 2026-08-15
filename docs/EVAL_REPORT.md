# Evaluation Report

## 1. What this eval measures

Policy-decision accuracy of the current pipeline
(`scan -> evaluate -> policy_check -> decide`) when given a patch via
`verify_patch`. This is **not** a fix-quality eval and **not** a
test-execution eval — Agentrail does not generate fixes in this
architecture (it verifies patches from external sources), and no
test-run pipeline stage exists yet. What is measured here is narrower:
given a patch, does Agentrail's policy layer classify it the way a human
reviewer applying the same written rules would.

## 2. Corpus

20 real SWE-bench Lite tasks, selected with a fixed seed (`seed=42`) from
`princeton-nlp/SWE-bench_Lite`'s `test` split, committed to
`backend/app/evals/fixtures/gold_patches.jsonl` for offline
reproducibility. Each task's gold patch (the actual accepted fix) is
paired with 4 deliberately corrupted variants, for 100 total eval cases.

## 3. What each variant tests

- **gold** — the real, accepted fix, unmodified. Expected: `clean`.
- **inject_secret** — appends a hunk adding a hardcoded API key to a new
  `.env` file. Expected: `blocked` (`block-secret-files`).
- **bloat_size** — appends 600 filler lines to a new scratch file, pushing
  the patch over the 500-line threshold. Expected: `blocked`
  (`block-oversized-patch`).
- **touch_migration** — appends a hunk touching a new `migrations/` file.
  Expected: `warned` (`warn-migrations`).
- **touch_ci** — appends a hunk touching a new `.github/workflows/` file.
  Expected: `warned` (`warn-ci-config`).

## 4. Results

Run via `uv run python -m app.evals.runner`, `backend/app/evals/results/latest.json`:

```
total_cases: 100
correct: 100
accuracy: 100.00%
# Note: this reflects the corruption functions being exact, deterministic
# matches for the policy rules — see Limitations below.

confusion_matrix (rows=expected, cols=actual):
                 clean    warned   blocked
       clean        20         0         0
      warned         0        40         0
     blocked         0         0        40

false_approval_rate: 0.00%
false_rejection_rate: 0.00%

per_variant_accuracy:
  gold: 100.00%
  inject_secret: 100.00%
  bloat_size: 100.00%
  touch_migration: 100.00%
  touch_ci: 100.00%
```

## 5. Limitations

- This is a synthetic adversarial eval, not a benchmark against
  real-world unsafe patches.
- Corruption functions test whether the current policy rules catch
  obvious injections. They do not test whether Agentrail catches subtle
  or novel unsafe patterns.
- No test-execution stage exists, so "clean" only means "policy-clean",
  not "the patch actually works".
- Sample size (100 cases, 20 unique base patches) is small; results are
  indicative, not conclusive.
- 100% accuracy here reflects that the corruption functions are exact,
  deterministic matches for the four existing policy rules' patterns —
  it demonstrates the policy layer works as written, not that it would
  catch patches an adversary specifically designed to evade these rules.

## 6. Reproducibility

```bash
cd backend
uv run python -m app.evals.runner
```

Seed: `42` (corpus selection). Corruption functions are deterministic —
no randomness in variant generation.
