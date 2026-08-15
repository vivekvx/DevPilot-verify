from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

logger = logging.getLogger("agentrail.exec.patcher")


class PatchApplicationError(RuntimeError):
    """Raised when a patch cannot be applied with either `patch` or `git apply`."""


def _diff_header_targets(patch_diff: str) -> list[str]:
    """Extract raw file targets from every `---`/`+++` header line.

    Deliberately does NOT assume the conventional `a/`/`b/` prefix the way
    app.policy.evaluator.parse_diff_files does — that assumption is fine for
    policy matching, but for a security check it's a bypass: a header like
    `--- foo/../../escape.txt` (no `a/` prefix) is a path `patch`/`git apply`
    will still happily act on, and skipping it here would mean this function
    never inspects it at all.
    """
    targets = []
    for line in patch_diff.splitlines():
        for prefix in ("--- ", "+++ "):
            if line.startswith(prefix):
                # Real unified-diff headers may carry a trailing
                # tab-separated timestamp after the path.
                path = line[len(prefix) :].split("\t", 1)[0].strip()
                if path and path != "/dev/null":
                    targets.append(path)
    return targets


def _strip_p1(path: str) -> str:
    """Mirror what `patch -p1` / `git apply -p1` actually strip.

    Both strip the smallest prefix through the first `/` — not "the a/ or
    b/ component": an absolute path's leading `/` counts as that first
    slash (leaving the rest as a path relative to cwd), and a path with no
    `a/`/`b/` prefix at all still has its first component stripped the same
    way. A bare filename with no `/` has nothing to strip.

    # assumes -p1: apply_patch_in_tempdir always invokes both tools with
    # `-p1`. If that strip level ever becomes configurable, this function's
    # stripping must change in lockstep or the containment check below will
    # validate against the wrong post-strip path.
    """
    if "/" in path:
        return path.split("/", 1)[1]
    return path


def _reject_path_traversal(repo_dir: Path, patch_diff: str) -> None:
    """Raise if any file the diff touches would resolve outside repo_dir.

    `git apply --unsafe-paths` and GNU patch's own path checks are not a
    reliable defense across platforms — this host's `patch` (BSD/Apple, not
    GNU) happily writes a `../escape.txt`-style target one directory above
    repo_dir with no error and no warning. Checked up front, before either
    tool runs, by reproducing the tool's own `-p1` stripping and then using
    the same resolve()+parents containment pattern as
    AGENTRAIL_ALLOWED_REPO_ROOTS (not a string-prefix check — a sibling
    directory whose name happens to start with repo_dir's name, e.g.
    `repo_evil` next to `repo`, must not pass a prefix check that isn't
    actually component-aware).
    """
    repo_dir_resolved = repo_dir.resolve()
    for raw in _diff_header_targets(patch_diff):
        stripped = _strip_p1(raw)
        target = (repo_dir / stripped).resolve()
        if target != repo_dir_resolved and repo_dir_resolved not in target.parents:
            raise PatchApplicationError(
                f"patch targets a path outside the repo: {raw}"
            )


def apply_patch_in_tempdir(
    source_repo: Path, patch_diff: str
) -> tuple[Path, Callable[[], None]]:
    """Copy source_repo into a fresh temp dir and apply patch_diff to it.

    Returns (repo_dir, cleanup_fn). On success, the caller owns cleanup_fn
    and must call it when the temp dir is no longer needed (the run's
    try/finally). On failure, the partial temp dir has no handle the caller
    could clean up with (the exception is raised before returning), so this
    function removes it itself before raising.
    """
    root = Path(tempfile.mkdtemp(prefix="agentrail_patch_"))
    repo_dir = root / "repo"
    shutil.copytree(source_repo, repo_dir, ignore=shutil.ignore_patterns(".git"))

    patch_file = root / "patch.diff"
    patch_file.write_text(patch_diff)

    def cleanup_fn() -> None:
        shutil.rmtree(root, ignore_errors=True)

    try:
        _reject_path_traversal(repo_dir, patch_diff)
    except PatchApplicationError:
        cleanup_fn()
        raise

    tool_used: str | None = None
    failures: list[str] = []

    if shutil.which("patch") is not None:
        result = subprocess.run(
            ["patch", "-p1", "--no-backup-if-mismatch", "--forward", "-i", str(patch_file)],
            cwd=repo_dir,
            shell=False,
            timeout=30,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            tool_used = "patch"
        else:
            failures.append(f"patch: {result.stderr.strip() or result.stdout.strip()}")

    if tool_used is None and shutil.which("git") is not None:
        result = subprocess.run(
            ["git", "apply", "-p1", str(patch_file)],
            cwd=repo_dir,
            shell=False,
            timeout=30,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            tool_used = "git apply"
        else:
            failures.append(f"git apply: {result.stderr.strip() or result.stdout.strip()}")

    if tool_used is None:
        cleanup_fn()
        if not failures:
            raise PatchApplicationError(
                "neither `patch` nor `git apply` is available on this host"
            )
        raise PatchApplicationError(
            "failed to apply patch: " + "; ".join(failures)
        )

    logger.info("applied patch using %s", tool_used)
    return repo_dir, cleanup_fn
