from __future__ import annotations

from typing import Callable, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from sqlalchemy.orm import Session

from app.audit.chain import append_audit_entry

SessionFactory = Callable[[], Session]


class RunState(TypedDict):
    run_id: str
    phase: str
    patch_source: str
    patch_diff: str | None
    notes: list[str]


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


def build_graph(
    checkpointer: BaseCheckpointSaver | None,
    session_factory: SessionFactory,
    interrupt_after: list[str] | None = None,
):
    graph = StateGraph(RunState)
    graph.add_node("scan", _make_node("scan", session_factory))
    graph.add_node("evaluate", _make_node("evaluate", session_factory))
    graph.add_node("decide", _make_node("decide", session_factory))

    graph.set_entry_point("scan")
    graph.add_edge("scan", "evaluate")
    graph.add_edge("evaluate", "decide")
    graph.add_edge("decide", END)

    return graph.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)
