from __future__ import annotations

from typing import TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph


class RunState(TypedDict):
    run_id: str
    phase: str
    patch_source: str
    patch_diff: str | None
    notes: list[str]


def scan(state: RunState) -> dict:
    return {"phase": "scan", "notes": state["notes"] + ["scan complete"]}


def evaluate(state: RunState) -> dict:
    return {"phase": "evaluate", "notes": state["notes"] + ["evaluate complete"]}


def decide(state: RunState) -> dict:
    return {"phase": "decide", "notes": state["notes"] + ["decide complete"]}


def build_graph(checkpointer: BaseCheckpointSaver | None, interrupt_after: list[str] | None = None):
    graph = StateGraph(RunState)
    graph.add_node("scan", scan)
    graph.add_node("evaluate", evaluate)
    graph.add_node("decide", decide)

    graph.set_entry_point("scan")
    graph.add_edge("scan", "evaluate")
    graph.add_edge("evaluate", "decide")
    graph.add_edge("decide", END)

    return graph.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)
