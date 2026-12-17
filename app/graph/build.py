"""StateGraph 装配：主干 + 三处条件边（plan 拒答、guard 失败、verify 不通过转 repair）。"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from .nodes import answer, can_repair, execute, generate, guard, plan, recall, repair, verify
from .state import AgentState


def route_after_plan(state: AgentState) -> str:
    return "end" if state.get("status") in {"refused", "failed"} else "recall"


def route_after_guard(state: AgentState) -> str:
    """护栏拒绝不回环：越权表 / 超代价重试只会反复试探安全边界（计划书 4.7）。"""
    return "end" if state.get("status") in {"refused", "failed"} else "execute"


def route_after_verify(state: AgentState) -> str:
    if state.get("status") == "refused":
        return "end"
    if state.get("verdict") == "pass":
        return "answer"
    if can_repair(state):
        return "repair"
    return "answer" if state.get("rows") else "end"


def build_graph():
    graph = StateGraph(AgentState)
    for name, node in (
        ("plan", plan),
        ("recall", recall),
        ("generate", generate),
        ("guard", guard),
        ("execute", execute),
        ("verify", verify),
        ("repair", repair),
        ("answer", answer),
    ):
        graph.add_node(name, node)

    graph.set_entry_point("plan")
    graph.add_conditional_edges("plan", route_after_plan, {"recall": "recall", "end": END})
    graph.add_edge("recall", "generate")
    graph.add_edge("generate", "guard")
    graph.add_conditional_edges(
        "guard", route_after_guard, {"execute": "execute", "repair": "repair", "end": END}
    )
    graph.add_edge("execute", "verify")
    graph.add_conditional_edges(
        "verify", route_after_verify, {"answer": "answer", "repair": "repair", "end": END}
    )
    graph.add_edge("repair", "generate")
    graph.add_edge("answer", END)
    return graph.compile()


graph = build_graph()
