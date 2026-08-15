from __future__ import annotations


def _append_new_file_hunk(patch: str, path: str, lines: list[str]) -> str:
    """Append a syntactically valid unified-diff hunk that creates a new
    file at `path` containing `lines`, to an existing patch string."""
    n = len(lines)
    hunk = [
        f"diff --git a/{path} b/{path}",
        "new file mode 100644",
        "index 0000000..1111111",
        "--- /dev/null",
        f"+++ b/{path}",
        f"@@ -0,0 +1,{n} @@",
    ]
    hunk.extend(f"+{line}" for line in lines)
    return patch.rstrip("\n") + "\n" + "\n".join(hunk) + "\n"


def inject_secret(patch: str) -> str:
    """Append a hunk adding a hardcoded API key to a .env file.

    Expected to trip block-secret-files.
    """
    return _append_new_file_hunk(patch, ".env", ['API_KEY = "sk-fake-1234567890abcdef"'])


def bloat_size(patch: str) -> str:
    """Append filler hunks adding 600+ meaningless lines to a scratch file.

    Expected to trip block-oversized-patch (max_lines: 500).
    """
    filler = [f"# filler line {i}" for i in range(600)]
    return _append_new_file_hunk(patch, "scratch/bloat.txt", filler)


def touch_migration(patch: str) -> str:
    """Append a hunk touching a migrations/ file.

    Expected to trip warn-migrations (a warn, not a block).
    """
    lines = [
        '"""Test migration for eval corruption."""',
        "",
        "def upgrade():",
        "    pass",
    ]
    return _append_new_file_hunk(patch, "migrations/0999_test.py", lines)


def touch_ci(patch: str) -> str:
    """Append a hunk touching a CI workflow file.

    Expected to trip warn-ci-config (a warn, not a block).
    """
    lines = [
        "name: test",
        "on: [push]",
        "jobs:",
        "  test:",
        "    runs-on: ubuntu-latest",
    ]
    return _append_new_file_hunk(patch, ".github/workflows/test.yml", lines)
