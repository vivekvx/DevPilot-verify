from __future__ import annotations

import shlex
import subprocess
import time
from pathlib import Path

MAX_OUTPUT_BYTES = 10 * 1024


def _truncate(text: str) -> tuple[str, bool]:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= MAX_OUTPUT_BYTES:
        return text, False
    return encoded[:MAX_OUTPUT_BYTES].decode("utf-8", errors="ignore"), True


def run_test_command(
    cwd: Path, command: str, allowlist: list[str], timeout_seconds: int = 300
) -> dict:
    argv = shlex.split(command)
    if not argv:
        return {
            "exit_code": None,
            "stdout": "",
            "stderr": "empty command",
            "duration_seconds": 0.0,
            "stdout_truncated": False,
            "stderr_truncated": False,
            "timed_out": False,
        }

    program = argv[0]
    if program not in allowlist:
        return {
            "exit_code": None,
            "stdout": "",
            "stderr": f"command not in allowlist: {program}",
            "duration_seconds": 0.0,
            "stdout_truncated": False,
            "stderr_truncated": False,
            "timed_out": False,
        }

    start = time.monotonic()
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )
        duration = time.monotonic() - start
        stdout, stdout_truncated = _truncate(result.stdout)
        stderr, stderr_truncated = _truncate(result.stderr)
        return {
            "exit_code": result.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "duration_seconds": duration,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - start
        partial_stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(
            "utf-8", errors="replace"
        )
        partial_stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode(
            "utf-8", errors="replace"
        )
        stdout, stdout_truncated = _truncate(partial_stdout)
        stderr, stderr_truncated = _truncate(partial_stderr)
        return {
            "exit_code": None,
            "stdout": stdout,
            "stderr": stderr,
            "duration_seconds": duration,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
            "timed_out": True,
        }
