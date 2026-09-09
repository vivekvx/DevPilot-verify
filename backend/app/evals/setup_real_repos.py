"""Idempotent fixture setup for the Phase 7 real-repo eval.

For each repo in fixtures/real_repos.jsonl: clone it, check out its
base_commit, extract the gold patch (base_commit..gold_patch_commit) to
fixtures/gold_patches_real/<repo_name>.diff, and build a venv with the
repo itself plus its listed requirements installed. Safe to re-run —
already-completed steps are skipped.

Expected runtime: ~5-10 minutes on a cold cache (8 clones + 8 venvs with
network installs); a few seconds on a warm cache (everything skipped).

CLI: `uv run python -m app.evals.setup_real_repos`
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
CACHE_DIR = EVALS_DIR / "cache"
REPOS_DIR = CACHE_DIR / "repos"
VENVS_DIR = CACHE_DIR / "venvs"
FIXTURES_DIR = EVALS_DIR / "fixtures"
REAL_REPOS_PATH = FIXTURES_DIR / "real_repos.jsonl"
GOLD_PATCHES_REAL_DIR = FIXTURES_DIR / "gold_patches_real"

# Marker file written only after a venv's installs all succeed, so a venv
# directory left behind by a failed/interrupted install is never mistaken
# for "done" on a re-run.
VENV_READY_MARKER = "SETUP_OK"

CLONE_DEPTH = 100
SUBPROCESS_TIMEOUT = 300


class SetupStepError(RuntimeError):
    """Raised internally for one repo's failing step; caught per-repo."""


@dataclass
class RepoResult:
    repo_name: str
    cloned: bool = False
    diff_extracted: bool = False
    venv_ready: bool = False
    error: str | None = None
    skipped_steps: list[str] = field(default_factory=list)


def _run(
    cmd: list[str], cwd: Path | None = None, timeout: int = SUBPROCESS_TIMEOUT
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=cwd,
        shell=False,
        timeout=timeout,
        capture_output=True,
        text=True,
        check=False,
    )


def load_manifest() -> list[dict]:
    entries = []
    with REAL_REPOS_PATH.open() as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def _current_head(repo_dir: Path) -> str | None:
    result = _run(["git", "rev-parse", "HEAD"], cwd=repo_dir)
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _fetch_commit(repo_dir: Path, commit: str) -> None:
    """Fetch a single commit by SHA directly, depth=1.

    GitHub (and most modern git hosts) allow fetching an arbitrary
    reachable commit SHA this way, not just refs — this is what makes
    the depth=100 clone below safe to keep small: for a base_commit or
    gold_patch_commit older than the last 100 commits on the default
    branch (true for half of this manifest's 8 repos, confirmed by
    testing against the real repos before writing this), the initial
    shallow clone simply won't contain it, and this direct fetch is the
    fallback that makes it available without re-cloning at a much
    larger (or unbounded) depth.
    """
    result = _run(["git", "fetch", "--depth=1", "origin", commit], cwd=repo_dir)
    if result.returncode != 0:
        raise SetupStepError(f"git fetch of commit {commit} failed: {result.stderr.strip()}")


def ensure_repo_checked_out(entry: dict, result: RepoResult) -> Path:
    repo_dir = REPOS_DIR / entry["repo_name"]
    base_commit = entry["base_commit"]

    if repo_dir.is_dir() and _current_head(repo_dir) == base_commit:
        result.cloned = True
        result.skipped_steps.append("clone+checkout (already at base_commit)")
        return repo_dir

    if repo_dir.is_dir():
        shutil.rmtree(repo_dir)
    REPOS_DIR.mkdir(parents=True, exist_ok=True)

    clone = _run(
        ["git", "clone", f"--depth={CLONE_DEPTH}", entry["clone_url"], str(repo_dir)],
        timeout=SUBPROCESS_TIMEOUT,
    )
    if clone.returncode != 0:
        raise SetupStepError(f"git clone failed: {clone.stderr.strip()}")

    checkout = _run(["git", "checkout", base_commit], cwd=repo_dir)
    if checkout.returncode != 0:
        # base_commit isn't within the shallow clone's history — fetch it
        # directly by SHA (see _fetch_commit) and retry.
        _fetch_commit(repo_dir, base_commit)
        checkout = _run(["git", "checkout", base_commit], cwd=repo_dir)
        if checkout.returncode != 0:
            raise SetupStepError(
                f"git checkout {base_commit} failed even after direct fetch: "
                f"{checkout.stderr.strip()}"
            )

    result.cloned = True
    return repo_dir


def extract_gold_patch(entry: dict, repo_dir: Path, result: RepoResult) -> None:
    out_path = GOLD_PATCHES_REAL_DIR / f"{entry['repo_name']}.diff"
    if out_path.exists() and out_path.stat().st_size > 0:
        result.diff_extracted = True
        result.skipped_steps.append("diff extraction (already present)")
        return

    gold_commit = entry["gold_patch_commit"]
    base_commit = entry["base_commit"]

    if _run(["git", "cat-file", "-e", gold_commit], cwd=repo_dir).returncode != 0:
        _fetch_commit(repo_dir, gold_commit)

    diff = _run(["git", "diff", f"{base_commit}..{gold_commit}"], cwd=repo_dir)
    if diff.returncode != 0:
        raise SetupStepError(f"git diff {base_commit}..{gold_commit} failed: {diff.stderr.strip()}")
    if not diff.stdout.strip():
        raise SetupStepError(
            f"git diff {base_commit}..{gold_commit} produced an empty diff — "
            "check the manifest's commit shas"
        )

    GOLD_PATCHES_REAL_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(diff.stdout)
    result.diff_extracted = True


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts" if sys.platform == "win32" else "bin") / "python"


def _find_python_binary(python_version: str) -> str:
    for candidate in (f"python{python_version}", f"python3.{python_version.split('.')[-1]}"):
        if shutil.which(candidate):
            return candidate
    raise SetupStepError(
        f"no python{python_version} interpreter found on this host "
        f"(tried `python{python_version}` on PATH)"
    )


def setup_venv(entry: dict, repo_dir: Path, result: RepoResult) -> None:
    venv_dir = VENVS_DIR / entry["repo_name"]
    marker = venv_dir / VENV_READY_MARKER
    if marker.exists():
        result.venv_ready = True
        result.skipped_steps.append("venv (already installed)")
        return

    if venv_dir.is_dir():
        shutil.rmtree(venv_dir)

    python_bin = _find_python_binary(entry["python_version"])
    VENVS_DIR.mkdir(parents=True, exist_ok=True)
    builder_result = _run([python_bin, "-m", "venv", str(venv_dir)])
    if builder_result.returncode != 0:
        raise SetupStepError(f"venv creation failed: {builder_result.stderr.strip()}")

    pip = [str(_venv_python(venv_dir)), "-m", "pip"]

    install_pkg = _run(
        [*pip, "install", "--quiet", "."], cwd=repo_dir, timeout=SUBPROCESS_TIMEOUT
    )
    if install_pkg.returncode != 0:
        raise SetupStepError(f"`pip install .` failed: {install_pkg.stderr.strip()[-2000:]}")

    requirements = entry.get("requirements", [])
    if requirements:
        install_reqs = _run(
            [*pip, "install", "--quiet", *requirements], timeout=SUBPROCESS_TIMEOUT
        )
        if install_reqs.returncode != 0:
            raise SetupStepError(
                f"`pip install {' '.join(requirements)}` failed: "
                f"{install_reqs.stderr.strip()[-2000:]}"
            )

    marker.write_text("ok\n")
    result.venv_ready = True


def setup_one(entry: dict) -> RepoResult:
    result = RepoResult(repo_name=entry["repo_name"])
    try:
        repo_dir = ensure_repo_checked_out(entry, result)
        extract_gold_patch(entry, repo_dir, result)
        setup_venv(entry, repo_dir, result)
    except SetupStepError as exc:
        result.error = str(exc)
    except Exception as exc:  # noqa: BLE001 — must never abort the whole run
        result.error = f"unexpected error: {exc!r}"
    return result


def _print_result(result: RepoResult) -> None:
    if result.error:
        print(f"[FAIL] {result.repo_name}: {result.error}")
        return
    status_bits = []
    status_bits.append("cloned" if result.cloned else "clone MISSING")
    status_bits.append("diff extracted" if result.diff_extracted else "diff MISSING")
    status_bits.append("venv ready" if result.venv_ready else "venv MISSING")
    note = f" ({'; '.join(result.skipped_steps)})" if result.skipped_steps else ""
    print(f"[OK]   {result.repo_name}: {', '.join(status_bits)}{note}")


def main() -> None:
    entries = load_manifest()
    start = time.monotonic()
    results = [setup_one(entry) for entry in entries]
    elapsed = time.monotonic() - start

    print()
    for result in results:
        _print_result(result)

    failures = [r for r in results if r.error]
    print()
    print(f"{len(results) - len(failures)}/{len(results)} repos fully set up.")
    if failures:
        print(f"{len(failures)} failed: {', '.join(r.repo_name for r in failures)}")
    print(f"Elapsed: {elapsed:.1f}s")


if __name__ == "__main__":
    main()
