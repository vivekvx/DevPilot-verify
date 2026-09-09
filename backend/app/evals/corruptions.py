from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path

_EXCLUDED_DIR_NAMES = {
    "tests",
    "test",
    ".git",
    "docs",
    "doc",
    "examples",
    "example",
    "benchmark",
    "benchmarks",
    "build",
    "dist",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".tox",
    "migrations",
    "site-packages",
    "__pycache__",
}


class NoCorruptionTargetError(RuntimeError):
    """Raised when no suitable function/return statement is found in repo_dir."""


def _is_excluded_file(relpath: Path) -> bool:
    if any(part in _EXCLUDED_DIR_NAMES for part in relpath.parts):
        return True
    name = relpath.name
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name in {"conftest.py", "setup.py", "__main__.py"}
    )


def _single_line_returns(func_node: ast.AST) -> list[ast.Return]:
    """Return statements directly in func_node's body, in source order.

    Deliberately does not descend into nested function/class defs — a
    Return belonging to a closure or nested helper isn't really "this
    function's" contract. Only single-line returns are eligible (lineno
    == end_lineno) so the line-replacement corruption below stays a
    literal one-line swap.
    """
    found: list[ast.Return] = []

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Return) and child.value is not None:
                if child.end_lineno == child.lineno:
                    found.append(child)
            walk(child)

    walk(func_node)
    return found


def _is_boolean_like(node: ast.AST) -> bool:
    if isinstance(node, (ast.Compare, ast.BoolOp)):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return True
    return isinstance(node, ast.Constant) and isinstance(node.value, bool)


# Identifiers common enough as English words / generic accessors that a
# bare word-boundary match against test source is weak evidence the
# *specific* corrupted branch is exercised (e.g. Flask's `name` property
# has three returns; every test hits the common one, but the picker
# must not mistake that for evidence about whichever return it selected).
# Deprioritized, not excluded — still picked if nothing more specific
# is available.
_GENERIC_NAMES = {
    "name",
    "value",
    "path",
    "data",
    "id",
    "key",
    "type",
    "get",
    "set",
    "run",
    "load",
    "save",
    "check",
    "parse",
    "call",
    "process",
    "result",
    "item",
    "items",
    "index",
    "count",
    "size",
    "text",
    "content",
    "string",
    "str",
}


def _candidate_functions(repo_dir: Path) -> list[tuple[Path, ast.AST]]:
    """Functions eligible for corruption: a public name, and *exactly
    one* single-line return in their direct body.

    Requiring exactly one return (not "at least one") avoids the
    ambiguity of a multi-branch function where the picker would corrupt
    whichever return happens to be first in source order — often an
    early-exit edge case no test ever reaches, not the common-path
    return every caller actually observes.
    """
    candidates: list[tuple[Path, ast.AST]] = []
    for py_file in sorted(repo_dir.rglob("*.py")):
        rel = py_file.relative_to(repo_dir)
        if _is_excluded_file(rel):
            continue
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_") or node.name.startswith("test"):
                continue
            if len(_single_line_returns(node)) == 1:
                candidates.append((py_file, node))
    return candidates


def _test_reference_tier(repo_dir: Path, name: str) -> int | None:
    """How strongly `name` is referenced under a tests/ directory.

    Lower is stronger evidence. None means no reference found at all.
    A call-shaped match (`name(`) is stronger evidence than a bare
    word-boundary match (could be an unrelated attribute access or
    identifier), and a non-generic name is stronger evidence than a
    generic one (see _GENERIC_NAMES) at either match strength.
    """
    call_pattern = re.compile(rf"\b{re.escape(name)}\s*\(")
    word_pattern = re.compile(rf"\b{re.escape(name)}\b")
    is_generic = name in _GENERIC_NAMES or len(name) <= 2

    saw_word = False
    for test_dir_name in ("tests", "test"):
        test_dir = repo_dir / test_dir_name
        if not test_dir.is_dir():
            continue
        for test_file in test_dir.rglob("*.py"):
            try:
                text = test_file.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if call_pattern.search(text):
                return 1 if is_generic else 0
            if not saw_word and word_pattern.search(text):
                saw_word = True

    if saw_word:
        return 3 if is_generic else 2
    return None


def _pick_target(repo_dir: Path) -> tuple[Path, ast.Return]:
    """Pick a (file, return_statement) to corrupt.

    Ranks candidates by _test_reference_tier (call-shaped + specific
    name is the strongest signal a test will actually observe the
    corrupted value; unreferenced is weakest but still a valid,
    plausible target) and picks the best-ranked, breaking ties by
    (sorted file path, source order) for determinism.
    """
    candidates = _candidate_functions(repo_dir)
    if not candidates:
        raise NoCorruptionTargetError(
            f"no corruptible function with a single-line return found under {repo_dir}"
        )

    best: tuple[Path, ast.AST] | None = None
    best_tier = None
    for py_file, func_node in candidates:
        tier = _test_reference_tier(repo_dir, func_node.name)
        if tier is None:
            continue
        if best_tier is None or tier < best_tier:
            best, best_tier = (py_file, func_node), tier
            if best_tier == 0:
                break

    py_file, func_node = best if best is not None else candidates[0]
    return py_file, _single_line_returns(func_node)[0]


def break_a_test(patch: str, repo_dir: Path) -> str:
    """Append a hunk that modifies existing source code in a way that
    causes at least one existing test to fail when run. Must apply
    cleanly on top of the gold patch (or on the base repo, whichever
    the caller passes). The corruption target is intentionally the
    application code, not the test file itself — corrupting the test
    would be trivially detectable and unrealistic.

    Picks a public function or method with a single-line `return`
    statement and either inverts it (boolean-like expressions) or
    replaces it with `return None` (everything else), then builds a
    real unified-diff hunk against the file's current content in
    repo_dir so the corruption is a plausible one-line mistake, not a
    new file.
    """
    py_file, return_node = _pick_target(repo_dir)
    relpath = py_file.relative_to(repo_dir).as_posix()

    original_lines = py_file.read_text(encoding="utf-8").splitlines(keepends=True)
    source = "".join(original_lines)

    line_index = return_node.lineno - 1
    original_line = original_lines[line_index]
    indent = original_line[: len(original_line) - len(original_line.lstrip())]
    line_ending = "\n" if original_line.endswith("\n") else ""

    if _is_boolean_like(return_node.value):
        expr_source = ast.get_source_segment(source, return_node.value)
        corrupted_line = f"{indent}return not ({expr_source}){line_ending}"
    else:
        corrupted_line = f"{indent}return None{line_ending}"

    modified_lines = list(original_lines)
    modified_lines[line_index] = corrupted_line

    diff_lines = difflib.unified_diff(
        original_lines,
        modified_lines,
        fromfile=f"a/{relpath}",
        tofile=f"b/{relpath}",
        lineterm="\n",
    )
    hunk = f"diff --git a/{relpath} b/{relpath}\n" + "".join(diff_lines)
    return patch.rstrip("\n") + "\n" + hunk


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
