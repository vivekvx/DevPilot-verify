from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import Base, engine
from app.main import app

CLEAN_PATCH = """\
diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +1,2 @@
 x = 1
+y = 2
"""


@pytest.fixture()
def source_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n")
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_trivial.py").write_text("def test_trivial():\n    assert True\n")
    (tests_dir / "test_trivial_fail.py").write_text("def test_fail():\n    assert False\n")
    return repo


@pytest.fixture()
def exec_client(tmp_path):
    """TestClient with both allowlists configured for test execution — the
    shared `client` fixture leaves AGENTRAIL_ALLOWED_REPO_ROOTS and
    AGENTRAIL_ALLOWED_TEST_COMMANDS unset (fail-closed), so this scopes
    both to just these tests."""
    os.environ["AGENTRAIL_ALLOWED_REPO_ROOTS"] = str(tmp_path)
    os.environ["AGENTRAIL_ALLOWED_TEST_COMMANDS"] = "pytest,python"
    get_settings.cache_clear()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=engine)

    os.environ.pop("AGENTRAIL_ALLOWED_REPO_ROOTS", None)
    os.environ.pop("AGENTRAIL_ALLOWED_TEST_COMMANDS", None)
    get_settings.cache_clear()


def test_passing_test_command_reports_success(exec_client: TestClient, source_repo: Path) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial.py",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["patch_applied"] is True
    assert state["test_result"]["exit_code"] == 0

    run_id = resp.json()["run_id"]
    audit = exec_client.get(f"/api/runs/{run_id}/audit").json()
    event_types = [e["event_type"] for e in audit]
    assert event_types.index("patch_applied") < event_types.index("test_completed")


def test_failing_test_command_completes_run_without_halting(
    exec_client: TestClient, source_repo: Path
) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial_fail.py",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["test_result"]["exit_code"] != 0
    assert state["phase"] == "decide"


def test_temp_repo_dir_is_removed_after_run_completes(
    exec_client: TestClient, source_repo: Path, monkeypatch
) -> None:
    import app.graph.pipeline as pipeline_module

    original = pipeline_module.apply_patch_in_tempdir
    captured: dict[str, Path] = {}

    def spy(source_repo_arg: Path, patch_diff: str):
        repo_dir, cleanup_fn = original(source_repo_arg, patch_diff)
        captured["repo_dir"] = repo_dir
        # apply_patch just created this dir — it must exist right now,
        # while the run is still in flight.
        assert repo_dir.exists()
        return repo_dir, cleanup_fn

    monkeypatch.setattr(pipeline_module, "apply_patch_in_tempdir", spy)

    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "pytest tests/test_trivial.py",
        },
    )
    assert resp.status_code == 201
    assert "repo_dir" in captured
    assert not captured["repo_dir"].exists()
    assert not captured["repo_dir"].parent.exists()


def test_command_not_in_allowlist_is_rejected_clearly(
    exec_client: TestClient, source_repo: Path
) -> None:
    resp = exec_client.post(
        "/api/runs/verify_patch",
        json={
            "patch_diff": CLEAN_PATCH,
            "repo_path": str(source_repo),
            "source": "manual",
            "test_command": "rm -rf /",
        },
    )
    assert resp.status_code == 201
    state = resp.json()["state"]
    assert state["test_result"]["exit_code"] is None
    assert "not in allowlist" in state["test_result"]["stderr"]
