from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from app.audit.chain import append_audit_entry, verify_chain
from app.db.models_audit import AuditLogEntry
from app.db.session import SessionLocal
from app.graph.pipeline import RunState

router = APIRouter(prefix="/api/runs", tags=["runs"])


class CreateRunRequest(BaseModel):
    patch_source: str = "manual"
    patch_diff: str | None = None


class RunResponse(BaseModel):
    run_id: str
    state: RunState


@router.post("", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
def create_run(body: CreateRunRequest, request: Request) -> RunResponse:
    graph = request.app.state.graph
    run_id = str(uuid.uuid4())
    initial_state: RunState = {
        "run_id": run_id,
        "phase": "pending",
        "patch_source": body.patch_source,
        "patch_diff": body.patch_diff,
        "notes": [],
    }
    config = {"configurable": {"thread_id": run_id}}

    with SessionLocal() as session:
        append_audit_entry(
            session,
            run_id,
            "run_created",
            {"patch_source": body.patch_source, "has_diff": body.patch_diff is not None},
        )
        session.commit()

    try:
        result = graph.invoke(initial_state, config=config)
    except Exception as exc:
        with SessionLocal() as session:
            append_audit_entry(
                session,
                run_id,
                "run_failed",
                {"error_type": type(exc).__name__, "error_message": str(exc)},
            )
            session.commit()
        raise

    with SessionLocal() as session:
        append_audit_entry(session, run_id, "run_completed", {"final_phase": result["phase"]})
        session.commit()

    return RunResponse(run_id=run_id, state=result)


@router.get("/{run_id}/status", response_model=RunResponse)
def get_run_status(run_id: str, request: Request) -> RunResponse:
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": run_id}}
    snapshot = graph.get_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return RunResponse(run_id=run_id, state=snapshot.values)


@router.post("/{run_id}/resume", response_model=RunResponse)
def resume_run(run_id: str, request: Request) -> RunResponse:
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": run_id}}
    snapshot = graph.get_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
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
