from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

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
    result = graph.invoke(initial_state, config=config)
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
