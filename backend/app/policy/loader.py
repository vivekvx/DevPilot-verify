from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal, Union

import yaml
from pydantic import BaseModel, Field, TypeAdapter, ValidationError


class FilePathMatch(BaseModel):
    type: Literal["file_path"]
    patterns: list[str]


class PatchSizeMatch(BaseModel):
    type: Literal["patch_size"]
    max_lines: int


Match = Annotated[Union[FilePathMatch, PatchSizeMatch], Field(discriminator="type")]


class PolicyRule(BaseModel):
    id: str
    description: str
    action: Literal["block", "warn"]
    severity: Literal["low", "medium", "high"]
    match: Match


class PolicyFileError(RuntimeError):
    """Raised when the policy file is missing, malformed, or fails validation."""


_PoliciesAdapter = TypeAdapter(list[PolicyRule])


def _resolve_path(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_file():
        return candidate

    # The app conventionally runs with cwd inside backend/, so a path
    # written relative to the repo root (e.g. "backend/policies/x.yaml")
    # won't resolve from there. Fall back to resolving relative to the
    # backend/ directory (two levels up from this file: policy/ -> app/).
    backend_dir = Path(__file__).resolve().parents[2]
    fallback = (
        backend_dir / Path(path).relative_to("backend")
        if path.startswith("backend/")
        else backend_dir / path
    )
    if fallback.is_file():
        return fallback

    return candidate


def load_policies(path: str) -> list[PolicyRule]:
    resolved = _resolve_path(path)

    try:
        raw_text = resolved.read_text()
    except OSError as exc:
        raise PolicyFileError(f"could not read policy file {path!r}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise PolicyFileError(f"policy file {path!r} is not valid YAML: {exc}") from exc

    if not isinstance(raw, dict) or "policies" not in raw:
        raise PolicyFileError(
            f"policy file {path!r} must be a mapping with a top-level 'policies' key"
        )

    try:
        return _PoliciesAdapter.validate_python(raw["policies"])
    except ValidationError as exc:
        raise PolicyFileError(f"policy file {path!r} failed validation: {exc}") from exc
