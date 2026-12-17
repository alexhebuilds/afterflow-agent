"""Main LangGraph topology. Checkpoint recovery always rebuilds the plan."""

from langgraph.graph import END, START, StateGraph

from app.agent.domain import request_handoff
from app.agent.runtime import StaleRun
from app.db import SessionLocal


def risk_assessment(state):
    parsed = state.get("understanding") or {}
    intents = parsed.get("intents", [])
    if parsed.get("safety"):
        risk = "safety"
    elif parsed.get("human_requested"):
        risk = "human"
    elif any(
        item.get("action", "none") != "none"
        or item.get("intent") in {"after_sales", "logistics", "policy"}
        for item in intents
    ):
        risk = "transactional"
    elif any(item.get("intent") == "troubleshoot" for item in intents):
        risk = "guidance"
    else:
        risk = "informational"
    return {"risk": risk}


def next_step(state):
    if state["risk"] in {"safety", "human"}:
        return "hitl"
    if state.get("stop"):
        return END
    if state.get("pending_clarification"):
        return "clarify"
    if state.get("resume_from") == "dispatch":
        return "planner"
    if state.get("awaiting_product_confirmation") or (
        state["understanding"].get("dialogue_act") in {"greeting", "thanks", "acknowledgement"}
        and not state.get("product_confirmed_this_turn")
    ):
        return "respond"
    return "planner"


def handoff(runtime, state):
    reason = (
        "请停止使用设备，等待工作人员安全处理"
        if state["risk"] == "safety"
        else "等待工作人员接手；信息和材料已保留"
    )
    with SessionLocal.begin() as db:
        service, job = runtime.lock(db)
        if not runtime.valid(db, job, service):
            raise StaleRun()
        request_handoff(db, service, reason)
    return {"stop": True}


def build_workflow(
    schema,
    *,
    context_loader,
    intent_router,
    planner,
    dispatch,
    reduce,
    evaluator,
    respond,
    clarify,
    hitl,
):
    graph = StateGraph(schema)
    for name, node in (
        ("context_loader", context_loader),
        ("intent_router", intent_router),
        ("risk_assessment", risk_assessment),
        ("planner", planner),
        ("dispatch", dispatch),
        ("reduce", reduce),
        ("evaluator", evaluator),
        ("respond", respond),
        ("clarify", clarify),
        ("hitl", hitl),
    ):
        graph.add_node(name, node)
    graph.add_conditional_edges(
        START,
        lambda state: state.get("resume_from", "understand"),
        {"understand": "context_loader", "dispatch": "risk_assessment", "respond": "respond"},
    )
    graph.add_edge("context_loader", "intent_router")
    graph.add_edge("intent_router", "risk_assessment")
    graph.add_conditional_edges(
        "risk_assessment", next_step, ["hitl", "clarify", "respond", "planner", END]
    )
    graph.add_edge("planner", "dispatch")
    graph.add_edge("dispatch", "reduce")
    graph.add_edge("reduce", "evaluator")
    graph.add_conditional_edges(
        "evaluator", lambda state: state["evaluation"]["next"], ["planner", "clarify", "respond"]
    )
    for node in ("respond", "clarify", "hitl"):
        graph.add_edge(node, END)
    return graph.compile()
