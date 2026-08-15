from __future__ import annotations

from pathlib import Path

from app.exec.runner import run_test_command


def test_command_not_in_allowlist_is_rejected_without_raising(tmp_path: Path) -> None:
    result = run_test_command(tmp_path, "rm -rf /", allowlist=["pytest", "python"])
    assert result["exit_code"] is None
    assert "not in allowlist: rm" in result["stderr"]


def test_allowed_python_command_runs_and_captures_stdout(tmp_path: Path) -> None:
    result = run_test_command(tmp_path, "python -c \"print(42)\"", allowlist=["python"])
    assert result["exit_code"] == 0
    assert "42" in result["stdout"]


def test_command_that_times_out_returns_partial_output(tmp_path: Path) -> None:
    result = run_test_command(
        tmp_path,
        "python -c \"import time; print('start'); time.sleep(5)\"",
        allowlist=["python"],
        timeout_seconds=1,
    )
    assert result["timed_out"] is True
    assert result["exit_code"] is None


def test_large_stdout_is_truncated_to_10240_bytes(tmp_path: Path) -> None:
    result = run_test_command(
        tmp_path,
        "python -c \"print('x' * 20000)\"",
        allowlist=["python"],
    )
    assert result["stdout_truncated"] is True
    assert len(result["stdout"].encode("utf-8")) == 10240
