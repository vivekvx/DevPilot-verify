from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from app.audit.chain import append_audit_entry, verify_chain
from app.core.config import get_settings
from app.db.models_audit import AuditLogEntry
from app.db.session import SessionLocal
from app.exec.cleanup import run_cleanup
from app.graph.pipeline import RunState

router = APIRouter(prefix="/api/runs", tags=["runs"])
policies_router = APIRouter(tags=["policies"])


class CreateRunRequest(BaseModel):
    patch_source: str = "manual"
    patch_diff: str | None = None


class RunResponse(BaseModel):
    run_id: str
    state: RunState


def _create_and_run(
    session_factory,
    graph,
    patch_source: str,
    patch_diff: str | None,
    extra_audit_payload: dict,
    repo_path: str | None = None,
    test_command: str | None = None,
) -> dict:
    run_id = str(uuid.uuid4())
    initial_state: RunState = {
        "run_id": run_id,
        "phase": "pending",
        "patch_source": patch_source,
        "patch_diff": patch_diff,
        "notes": [],
        "policy_hits": [],
        "policy_decision": "pending",
        "repo_path": repo_path,
        "patch_applied": None,
        "test_command": test_command,
        "test_result": None,
        "risk_score": None,
        "risk_band": None,
        "risk_factors": [],
        "final_decision": None,
        "_temp_repo_path": None,
    }
    config = {"configurable": {"thread_id": run_id}}

    with session_factory() as session:
        append_audit_entry(
            session,
            run_id,
            "run_created",
            {
                "patch_source": patch_source,
                "has_diff": patch_diff is not None,
                **extra_audit_payload,
            },
        )
        session.commit()

    result: dict | None = None
    try:
        result = graph.invoke(initial_state, config=config)
    except Exception as exc:
        with session_factory() as session:
            append_audit_entry(
                session,
                run_id,
                "run_failed",
                {"error_type": type(exc).__name__, "error_message": str(exc)},
            )
            session.commit()
        raise
    finally:
        # apply_patch's temp dir must not survive past the run regardless
        # of how it ended. run_cleanup pops and invokes the cleanup_fn
        # apply_patch registered (process-local registry — a process
        # restart between apply_patch and this line leaks the temp dir,
        # see KNOWN_ISSUES.md). This only fires when apply_patch actually
        # registered something; an exception raised inside apply_patch
        # itself already cleans up after itself (see patcher.py).
        run_cleanup(run_id)

    with session_factory() as session:
        append_audit_entry(session, run_id, "run_completed", {"final_phase": result["phase"]})
        session.commit()

    return {"run_id": run_id, "state": result}


@router.post("", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
def create_run(body: CreateRunRequest, request: Request) -> RunResponse:
    outcome = _create_and_run(
        SessionLocal, request.app.state.graph, body.patch_source, body.patch_diff, {}
    )
    return RunResponse(**outcome)


class VerifyPatchRequest(BaseModel):
    patch_diff: str
    repo_path: str
    source: Literal["cursor", "claude-code", "copilot", "manual", "other"]
    description: str | None = None
    test_command: str | None = None


class VerifyPatchResponse(RunResponse):
    source: str
    repo_path: str


@router.post(
    "/verify_patch", response_model=VerifyPatchResponse, status_code=status.HTTP_201_CREATED
)
def verify_patch(body: VerifyPatchRequest, request: Request) -> VerifyPatchResponse:
    if not os.path.isdir(body.repo_path):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"repo_path does not exist or is not a directory: {body.repo_path}",
        )

    resolved_repo_path = Path(body.repo_path).resolve()
    allowed_roots = get_settings().allowed_repo_roots_list

    if not allowed_roots:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No repo roots are configured (AGENTRAIL_ALLOWED_REPO_ROOTS is unset). "
            "verify_patch fails closed and accepts no repo_path until this is set.",
        )

    is_allowed = any(
        resolved_repo_path == Path(root).resolve()
        or Path(root).resolve() in resolved_repo_path.parents
        for root in allowed_roots
    )
    if not is_allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"repo_path {resolved_repo_path} is not within an allowed repo root",
        )

    outcome = _create_and_run(
        SessionLocal,
        request.app.state.graph,
        body.source,
        body.patch_diff,
        {"repo_path": body.repo_path, "description": body.description},
        repo_path=body.repo_path,
        test_command=body.test_command,
    )
    return VerifyPatchResponse(**outcome, source=body.source, repo_path=body.repo_path)


def _get_state_or_404(graph, config: dict):
    try:
        snapshot = graph.get_state(config)
    except ValueError as exc:
        # LangGraph raises a bare ValueError when compiled with no
        # checkpointer (CHECKPOINT_ENABLED=false) — state was never
        # persisted, so it genuinely can't be queried. Surface this as a
        # clean error instead of an unhandled 500.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Run state is not queryable: {exc}. Set CHECKPOINT_ENABLED=true "
            "and POSTGRES_URL to enable it.",
        ) from exc
    if not snapshot.values:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return snapshot


@router.get("/{run_id}/status", response_model=RunResponse)
def get_run_status(run_id: str, request: Request) -> RunResponse:
    """Note: state.test_result.stdout/stderr, if present, are truncated to
    10KB each (see app.exec.runner.MAX_OUTPUT_BYTES) — the untruncated
    output is never persisted anywhere, so there is no separate endpoint
    that could return more than this."""
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": run_id}}
    snapshot = _get_state_or_404(graph, config)
    return RunResponse(run_id=run_id, state=snapshot.values)


@router.post("/{run_id}/resume", response_model=RunResponse)
def resume_run(run_id: str, request: Request) -> RunResponse:
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": run_id}}
    _get_state_or_404(graph, config)
    result = graph.invoke(None, config=config)
    return RunResponse(run_id=run_id, state=result)


class AuditEntryResponse(BaseModel):
    id: int
    timestamp: str
    event_type: str
    payload_json: dict
    prev_hash: str
    entry_hash: str


class VerifyChainResponse(BaseModel):
    valid: bool
    first_bad_entry_id: int | None = None


@router.get("/{run_id}/audit", response_model=list[AuditEntryResponse])
def get_run_audit(run_id: str) -> list[AuditEntryResponse]:
    with SessionLocal() as session:
        entries = (
            session.execute(
                select(AuditLogEntry)
                .where(AuditLogEntry.run_id == run_id)
                .order_by(AuditLogEntry.id.asc())
            )
            .scalars()
            .all()
        )
        if not entries:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        return [
            AuditEntryResponse(
                id=e.id,
                timestamp=e.timestamp.isoformat(),
                event_type=e.event_type,
                payload_json=e.payload_json,
                prev_hash=e.prev_hash,
                entry_hash=e.entry_hash,
            )
            for e in entries
        ]


@router.post("/{run_id}/audit/verify", response_model=VerifyChainResponse)
def verify_run_audit(run_id: str) -> VerifyChainResponse:
    with SessionLocal() as session:
        valid, first_bad_entry_id = verify_chain(session, run_id)
    return VerifyChainResponse(valid=valid, first_bad_entry_id=first_bad_entry_id)


class PolicySummary(BaseModel):
    id: str
    description: str
    action: str
    severity: str


@policies_router.get("/policies", response_model=list[PolicySummary])
def list_policies(request: Request) -> list[PolicySummary]:
    return [
        PolicySummary(
            id=p.id, description=p.description, action=p.action, severity=p.severity
        )
        for p in request.app.state.policies
    ]


class DecisionRuleSummary(BaseModel):
    id: str
    description: str
    when: dict[str, str]
    decision: str


@policies_router.get("/decision_rules", response_model=list[DecisionRuleSummary])
def list_decision_rules(request: Request) -> list[DecisionRuleSummary]:
    """Ordered — index in this list is evaluation order, first-match-wins.
    The last entry is always the catch-all (empty `when`)."""
    return [
        DecisionRuleSummary(
            id=r.id, description=r.description, when=r.when, decision=r.decision
        )
        for r in request.app.state.decision_rules
    ]
