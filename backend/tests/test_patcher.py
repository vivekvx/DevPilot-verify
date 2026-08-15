from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.exec.patcher import (
    PatchApplicationError,
    _reject_path_traversal,
    apply_patch_in_tempdir,
)

PATH_TRAVERSAL_PATCH = """\
--- a/../escape.txt
+++ b/../escape.txt
@@ -0,0 +1 @@
+pwned
"""

VALID_PATCH = """\
--- a/hello.txt
+++ b/hello.txt
@@ -1,2 +1,2 @@
 line1
-line2
+line2 modified
"""

MALFORMED_PATCH = "this is not a diff at all\njust garbage text\n"

MISSING_FILE_PATCH = """\
--- a/does_not_exist.txt
+++ b/does_not_exist.txt
@@ -1,2 +1,2 @@
 line1
-line2
+line2 modified
"""


@pytest.fixture()
def source_repo(tmp_path) -> Path:
    repo = tmp_path / "source_repo"
    repo.mkdir()
    (repo / "hello.txt").write_text("line1\nline2\n")
    return repo


def test_apply_valid_patch_succeeds(source_repo) -> None:
    repo_dir, cleanup_fn = apply_patch_in_tempdir(source_repo, VALID_PATCH)
    try:
        assert repo_dir.exists()
        assert (repo_dir / "hello.txt").read_text() == "line1\nline2 modified\n"
    finally:
        cleanup_fn()


def test_apply_malformed_patch_raises_clear_error(source_repo) -> None:
    with pytest.raises(PatchApplicationError):
        apply_patch_in_tempdir(source_repo, MALFORMED_PATCH)


def test_apply_patch_referencing_missing_file_raises(source_repo) -> None:
    with pytest.raises(PatchApplicationError):
        apply_patch_in_tempdir(source_repo, MISSING_FILE_PATCH)


def test_cleanup_fn_removes_temp_dir(source_repo) -> None:
    repo_dir, cleanup_fn = apply_patch_in_tempdir(source_repo, VALID_PATCH)
    temp_root = repo_dir.parent
    assert temp_root.exists()
    cleanup_fn()
    assert not temp_root.exists()


def test_path_traversal_rejected_by_patch_tool(source_repo, monkeypatch) -> None:
    if shutil.which("patch") is None:
        pytest.skip("`patch` is not installed on this host")
    # Force the `git apply` fallback off so this exercises the `patch` code
    # path specifically, not whichever tool happens to run first.
    real_which = shutil.which
    monkeypatch.setattr(
        "app.exec.patcher.shutil.which",
        lambda name: None if name == "git" else real_which(name),
    )
    with pytest.raises(PatchApplicationError):
        apply_patch_in_tempdir(source_repo, PATH_TRAVERSAL_PATCH)
    assert not (source_repo.parent / "escape.txt").exists()


def test_path_traversal_rejected_by_git_apply_fallback(source_repo, monkeypatch) -> None:
    if shutil.which("git") is None:
        pytest.skip("`git` is not installed on this host")
    # Force `patch` off so this exercises the `git apply` fallback path
    # specifically, not whichever tool happens to run first.
    real_which = shutil.which
    monkeypatch.setattr(
        "app.exec.patcher.shutil.which",
        lambda name: None if name == "patch" else real_which(name),
    )
    with pytest.raises(PatchApplicationError):
        apply_patch_in_tempdir(source_repo, PATH_TRAVERSAL_PATCH)
    assert not (source_repo.parent / "escape.txt").exists()


# --- _reject_path_traversal unit coverage -----------------------------------
#
# Each entry is a raw `--- `/`+++ ` header value (no prefix) exercising one
# traversal variant. All of these must be REJECTED.
MALICIOUS_TARGETS = [
    pytest.param("a/../escape.txt", id="single-level-with-a-prefix"),
    pytest.param(
        "a/foo/../../escape.txt", id="nested-dotdot-with-a-prefix"
    ),
    pytest.param(
        "foo/../../escape.txt", id="nested-dotdot-no-a-b-prefix (the bypass this check exists for)"
    ),
    pytest.param(
        "a/../../../etc/passwd", id="deep-nested-dotdot"
    ),
    pytest.param(
        "a/../repo_evil/escape.txt",
        id="sibling-prefix-string-match (repo_evil starts with repo_dir's name)",
    ),
    pytest.param("a//etc/passwd", id="absolute-path-after-a-prefix"),
    pytest.param(
        "a/./../../escape.txt", id="interspersed-dot-segments"
    ),
]

# Each entry must resolve INSIDE repo_dir and must NOT be rejected. Includes
# two cases that look dangerous but aren't: -p1 strips exactly one leading
# pathname component regardless of what it is, so a bare ".." or a leading
# "/" gets stripped away entirely, landing the remainder inside repo_dir —
# confirmed against the real `patch` binary, not just this function's model
# of it.
BENIGN_TARGETS = [
    pytest.param("a/hello.txt", id="ordinary-file"),
    pytest.param(
        "a/subdir/../hello.txt", id="dotdot-that-resolves-back-inside"
    ),
    pytest.param(
        "a/./hello.txt", id="leading-dot-segment-stays-inside"
    ),
    pytest.param(
        "../escape.txt",
        id="single-dotdot-no-prefix (the leading .. IS the stripped component)",
    ),
    pytest.param(
        "/etc/passwd",
        id="absolute-path-no-prefix (the leading / IS the stripped component)",
    ),
    pytest.param(
        "..\\escape.txt",
        id="windows-style-backslash (not a POSIX separator, stays a literal filename)",
    ),
    pytest.param(
        "a/%2e%2e%2fescape.txt",
        id="url-encoded-dotdot (not decoded by patch tooling, literal filename)",
    ),
]


@pytest.mark.parametrize("raw_target", MALICIOUS_TARGETS)
def test_reject_path_traversal_rejects_malicious_targets(tmp_path, raw_target) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    diff = f"--- {raw_target}\n+++ {raw_target}\n@@ -0,0 +1 @@\n+pwned\n"
    with pytest.raises(PatchApplicationError):
        _reject_path_traversal(repo_dir, diff)


@pytest.mark.parametrize("raw_target", BENIGN_TARGETS)
def test_reject_path_traversal_allows_benign_targets(tmp_path, raw_target) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    diff = f"--- {raw_target}\n+++ {raw_target}\n@@ -0,0 +1 @@\n+ok\n"
    _reject_path_traversal(repo_dir, diff)  # must not raise


def test_reject_path_traversal_catches_symlink_escape(tmp_path) -> None:
    # A live symlink inside repo_dir pointing outside it — even though
    # apply_patch_in_tempdir's own copytree() call (symlinks=False) never
    # produces one from source_repo content, this confirms the resolve()
    # containment check itself handles a symlink escape if one is ever
    # present, rather than relying on copytree behavior as the only defense.
    outside = tmp_path / "outside"
    outside.mkdir()
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "link").symlink_to(outside, target_is_directory=True)
    diff = "--- a/link/escape.txt\n+++ a/link/escape.txt\n@@ -0,0 +1 @@\n+pwned\n"
    with pytest.raises(PatchApplicationError):
        _reject_path_traversal(repo_dir, diff)


def test_full_flow_rejects_no_a_b_prefix_traversal(source_repo) -> None:
    # The exact bypass class this check was rewritten for: a diff header
    # with embedded ../ segments but no a/ or b/ prefix. Confirmed against
    # the real `patch` binary before this fix: without this check, `patch`
    # writes the file one directory above repo_dir's parent, genuinely
    # outside the temp tree apply_patch_in_tempdir controls.
    diff = "--- foo/../../escape.txt\n+++ foo/../../escape.txt\n@@ -0,0 +1 @@\n+pwned\n"
    with pytest.raises(PatchApplicationError):
        apply_patch_in_tempdir(source_repo, diff)
    assert not (source_repo.parent.parent / "escape.txt").exists()
