from __future__ import annotations

import re

from app.policy.loader import FilePathMatch, PatchSizeMatch, PolicyRule


def parse_diff_files(patch_diff: str) -> list[str]:
    if not patch_diff:
        return []

    files: list[str] = []
    for line in patch_diff.splitlines():
        for prefix in ("+++ b/", "--- a/"):
            if line.startswith(prefix):
                path = line[len(prefix) :].strip()
                if path != "/dev/null" and path not in files:
                    files.append(path)
    return files


def count_diff_lines(patch_diff: str) -> int:
    if not patch_diff:
        return 0

    count = 0
    for line in patch_diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+") or line.startswith("-"):
            count += 1
    return count


def evaluate_policies(policies: list[PolicyRule], patch_diff: str) -> list[dict]:
    if not patch_diff:
        return []

    files = parse_diff_files(patch_diff)
    size = count_diff_lines(patch_diff)

    hits: list[dict] = []
    for rule in policies:
        if isinstance(rule.match, FilePathMatch):
            matched_files = [
                f for f in files if any(re.search(p, f) for p in rule.match.patterns)
            ]
            if matched_files:
                hits.append(
                    {
                        "rule_id": rule.id,
                        "description": rule.description,
                        "action": rule.action,
                        "severity": rule.severity,
                        "matched_files": matched_files,
                        "matched_size": None,
                    }
                )
        elif isinstance(rule.match, PatchSizeMatch):
            if size > rule.match.max_lines:
                hits.append(
                    {
                        "rule_id": rule.id,
                        "description": rule.description,
                        "action": rule.action,
                        "severity": rule.severity,
                        "matched_files": None,
                        "matched_size": size,
                    }
                )

    return hits


def decide_from_hits(hits: list[dict]) -> str:
    if any(h["action"] == "block" for h in hits):
        return "blocked"
    if any(h["action"] == "warn" for h in hits):
        return "warned"
    return "clean"
