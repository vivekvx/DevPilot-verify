from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.evals.corruptions import break_a_test
from app.exec.patcher import apply_patch_in_tempdir
from app.policy.evaluator import parse_diff_files


@pytest.fixture()
def fixture_repo(tmp_path) -> Path:
    """A minimal, real, importable Python package with one test module.

    `add` is referenced by name in tests/test_calc.py, so
    `_pick_target`'s test-reference heuristic should choose it
    deterministically over `is_even` (which is also test-referenced but
    appears later in calc.py).
    """
    repo = tmp_path / "fixture_repo"
    (repo / "mypkg").mkdir(parents=True)
    (repo / "tests").mkdir()

    (repo / "mypkg" / "__init__.py").write_text("")
    (repo / "mypkg" / "calc.py").write_text(
        "def add(a, b):\n"
        "    return a + b\n"
        "\n"
        "\n"
        "def is_even(n):\n"
        "    return n % 2 == 0\n"
    )
    (repo / "tests" / "__init__.py").write_text("")
    (repo / "tests" / "test_calc.py").write_text(
        "from mypkg.calc import add, is_even\n"
        "\n"
        "\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
        "\n"
        "\n"
        "def test_is_even():\n"
        "    assert is_even(4) is True\n"
        "    assert is_even(3) is False\n"
    )
    return repo


def _run_pytest(repo_dir: Path, test_path: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", test_path, "-x"],
        cwd=repo_dir,
        env={"PYTHONPATH": str(repo_dir)},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_break_a_test_targets_calc_add(fixture_repo) -> None:
    corrupted = break_a_test("", fixture_repo)
    files = parse_diff_files(corrupted)
    assert files == ["mypkg/calc.py"]
    assert "+    return None" in corrupted
    assert "-    return a + b" in corrupted


def test_break_a_test_produces_valid_diff_that_applies_cleanly(fixture_repo) -> None:
    corrupted = break_a_test("", fixture_repo)

    repo_dir, cleanup_fn = apply_patch_in_tempdir(fixture_repo, corrupted)
    try:
        assert repo_dir.exists()
        assert "return None" in (repo_dir / "mypkg" / "calc.py").read_text()
    finally:
        cleanup_fn()


def test_break_a_test_causes_target_test_to_fail(fixture_repo) -> None:
    corrupted = break_a_test("", fixture_repo)
    repo_dir, cleanup_fn = apply_patch_in_tempdir(fixture_repo, corrupted)
    try:
        result = _run_pytest(repo_dir, "tests/test_calc.py::test_add")
        assert result.returncode != 0
        assert "1 failed" in result.stdout
    finally:
        cleanup_fn()


def test_break_a_test_does_not_touch_baseline_test(fixture_repo) -> None:
    baseline = _run_pytest(fixture_repo, "tests/test_calc.py")
    assert baseline.returncode == 0
    assert "2 passed" in baseline.stdout


def test_break_a_test_does_not_modify_any_test_file(fixture_repo) -> None:
    corrupted = break_a_test("", fixture_repo)
    files = parse_diff_files(corrupted)
    assert all(not f.startswith("tests/") for f in files)
