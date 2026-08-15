from __future__ import annotations

from pathlib import Path
from typing import Annotated, Callable, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from pydantic import Field as PydanticField
from sqlalchemy.orm import Session

from app.audit.chain import append_audit_entry
from app.exec.cleanup import register_cleanup
from app.exec.patcher import PatchApplicationError, apply_patch_in_tempdir
from app.exec.runner import run_test_command
from app.policy.evaluator import decide_from_hits, evaluate_policies
from app.policy.loader import PolicyRule

SessionFactory = Callable[[], Session]


class RunState(TypedDict):
    run_id: str
    phase: str
    patch_source: str
    patch_diff: str | None
    notes: list[str]
    policy_hits: list[dict]
    policy_decision: str
    repo_path: str | None
    patch_applied: bool | None
    test_command: str | None
    test_result: dict | None
    # Internal only — points at the temp dir apply_patch created, so
    # test_run and _create_and_run's cleanup can find it. Field(exclude=True)
    # keeps it out of API responses; it's a server-side filesystem path, not
    # something callers should see or rely on.
    _temp_repo_path: Annotated[str | None, PydanticField(exclude=True)]


def _make_node(name: str, session_factory: SessionFactory):
    def node(state: RunState) -> dict:
        run_id = state["run_id"]
        with session_factory() as session:
            append_audit_entry(session, run_id, "node_started", {"node": name})
            session.commit()

        result = {"phase": name, "notes": state["notes"] + [f"{name} complete"]}

        with session_factory() as session:
            append_audit_entry(
                session, run_id, "node_completed", {"node": name, "phase": result["phase"]}
            )
            session.commit()

        return result

    node.__name__ = name
    return node


def _make_policy_check_node(session_factory: SessionFactory, policies: list[PolicyRule]):
    name = "policy_check"

    def node(state: RunState) -> dict:
        run_id = state["run_id"]
        with session_factory() as session:
            append_audit_entry(session, run_id, "node_started", {"node": name})
            session.commit()

        hits = evaluate_policies(policies, state.get("patch_diff"))
        decision = decide_from_hits(hits)

        # Written for every run, even when hits is empty — the absence of a
        # hit is itself a decision worth an audit trail entry.
        with session_factory() as session:
            append_audit_entry(
                session, run_id, "policy_evaluated", {"hits": hits, "decision": decision}
            )
            session.commit()

        result = {
            "phase": name,
            "notes": state["notes"] + [f"{name} complete"],
            "policy_hits": hits,
            "policy_decision": decision,
        }

        with session_factory() as session:
            append_audit_entry(
                session, run_id, "node_completed", {"node": name, "phase": result["phase"]}
            )
            session.commit()

        return result

    node.__name__ = name
    return node


def _make_apply_patch_node(session_factory: SessionFactory):
    name = "apply_patch"

    def node(state: RunState) -> dict:
        run_id = state["run_id"]
        with session_factory() as session:
            append_audit_entry(session, run_id, "node_started", {"node": name})
            session.commit()

        patch_diff = state.get("patch_diff")
        repo_path = state.get("repo_path")
        patch_applied = False
        temp_repo_path: str | None = None
        error: str | None = None

        if not patch_diff or not repo_path:
            error = "no patch_diff or repo_path on this run"
        else:
            try:
                repo_dir, cleanup_fn = apply_patch_in_tempdir(Path(repo_path), patch_diff)
                register_cleanup(run_id, cleanup_fn)
                patch_applied = True
                temp_repo_path = str(repo_dir)
            except PatchApplicationError as exc:
                error = str(exc)

        with session_factory() as session:
            append_audit_entry(
                session,
                run_id,
                "patch_applied",
                {
                    "success": patch_applied,
                    "temp_path_present": temp_repo_path is not None,
                    "error": error,
                },
            )
            session.commit()

        result = {
            "phase": name,
            "notes": state["notes"] + [f"{name} complete"],
            "patch_applied": patch_applied,
            "_temp_repo_path": temp_repo_path,
        }

        with session_factory() as session:
            append_audit_entry(
                session, run_id, "node_completed", {"node": name, "phase": result["phase"]}
            )
            session.commit()

        return result

    node.__name__ = name
    return node


def _make_test_run_node(session_factory: SessionFactory, allowed_test_commands: list[str]):
    name = "test_run"

    def node(state: RunState) -> dict:
        run_id = state["run_id"]
        with session_factory() as session:
            append_audit_entry(session, run_id, "node_started", {"node": name})
            session.commit()

        test_result: dict | None = None

        if not state.get("patch_applied"):
            with session_factory() as session:
                append_audit_entry(
                    session, run_id, "test_skipped", {"reason": "patch was not applied"}
                )
                session.commit()
        elif not state.get("test_command"):
            with session_factory() as session:
                append_audit_entry(
                    session, run_id, "test_skipped", {"reason": "no test_command configured"}
                )
                session.commit()
        else:
            test_result = run_test_command(
                Path(state["_temp_repo_path"]), state["test_command"], allowed_test_commands
            )
            with session_factory() as session:
                append_audit_entry(session, run_id, "test_completed", test_result)
                session.commit()

        result = {
            "phase": name,
            "notes": state["notes"] + [f"{name} complete"],
            "test_result": test_result,
        }

        with session_factory() as session:
            append_audit_entry(
                session, run_id, "node_completed", {"node": name, "phase": result["phase"]}
            )
            session.commit()

        return result

    node.__name__ = name
    return node


def build_graph(
    checkpointer: BaseCheckpointSaver | None,
    session_factory: SessionFactory,
    policies: list[PolicyRule] | None = None,
    allowed_test_commands: list[str] | None = None,
    interrupt_after: list[str] | None = None,
):
    graph = StateGraph(RunState)
    graph.add_node("scan", _make_node("scan", session_factory))
    graph.add_node("evaluate", _make_node("evaluate", session_factory))
    graph.add_node("policy_check", _make_policy_check_node(session_factory, policies or []))
    graph.add_node("apply_patch", _make_apply_patch_node(session_factory))
    graph.add_node(
        "test_run", _make_test_run_node(session_factory, allowed_test_commands or [])
    )
    graph.add_node("decide", _make_node("decide", session_factory))

    graph.set_entry_point("scan")
    graph.add_edge("scan", "evaluate")
    graph.add_edge("evaluate", "policy_check")
    graph.add_edge("policy_check", "apply_patch")
    graph.add_edge("apply_patch", "test_run")
    graph.add_edge("test_run", "decide")
    graph.add_edge("decide", END)

    return graph.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)
