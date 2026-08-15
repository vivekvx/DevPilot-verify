from __future__ import annotations

from typing import Callable, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from app.audit.chain import append_audit_entry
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


def build_graph(
    checkpointer: BaseCheckpointSaver | None,
    session_factory: SessionFactory,
    policies: list[PolicyRule] | None = None,
    interrupt_after: list[str] | None = None,
):
    graph = StateGraph(RunState)
    graph.add_node("scan", _make_node("scan", session_factory))
    graph.add_node("evaluate", _make_node("evaluate", session_factory))
    graph.add_node("policy_check", _make_policy_check_node(session_factory, policies or []))
    graph.add_node("decide", _make_node("decide", session_factory))

    graph.set_entry_point("scan")
    graph.add_edge("scan", "evaluate")
    graph.add_edge("evaluate", "policy_check")
    graph.add_edge("policy_check", "decide")
    graph.add_edge("decide", END)

    return graph.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)
