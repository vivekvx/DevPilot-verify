from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.exec.patcher import PatchApplicationError, apply_patch_in_tempdir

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
