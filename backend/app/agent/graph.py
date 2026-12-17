"""Assemble the per-turn graph. Edges and risk routes live in workflow.py."""

from functools import partial
from typing import TypedDict

from app.agent.execution import execution_nodes
from app.agent.planning import evaluator, planner
from app.agent.provider import structured
from app.agent.turn.experts import expert_graph
from app.agent.turn.intake import understand
from app.agent.turn.request import local_understanding
from app.agent.turn.request import normalize_request as normalize_request
from app.agent.turn.response import clarify, respond
from app.agent.turn_context import conversation_history as conversation_history
from app.agent.turn_context import load_context
from app.agent.workflow import build_workflow, handoff
from app.config import get_settings
from app.visual_catalog import retrieve_visual_product_candidates


class GraphState(TypedDict, total=False):
    run_id: str
    attempt_id: str
    session_id: str
    source_message_id: str
    understanding: dict
    normalized_request: dict
    risk: str
    evaluation: dict
    round_no: int
    previous_board: dict
    blackboard: dict
    delegation_refs: list[str]
    result_refs: list[str]
    response: dict
    stop: bool
    awaiting_product_confirmation: bool
    product_confirmed_this_turn: bool
    pending_clarification: dict
    go_clarify: bool
    resume_from: str


async def execute_graph(runtime, initial):
    settings = get_settings()
    configured = bool(settings.llm_api_key and settings.llm_model)
    # Keep raw messages, attachments and ORM objects out of persisted checkpoints.
    turn = {}

    async def context_loader(state):
        runtime.checkpoint(
            "understand",
            "understanding",
            {"source_message_id": state["source_message_id"]},
            graph_state=state,
        )
        turn.update(load_context(state))
        return {}

    async def intent_router(state):
        try:
            return await understand(
                state,
                turn,
                runtime,
                configured=configured,
                structured=structured,
                local_understanding=local_understanding,
                retrieve_visual_product_candidates=retrieve_visual_product_candidates,
            )
        finally:
            turn.clear()

    dispatch, reduce = execution_nodes(
        runtime,
        configured,
        expert_graph=partial(expert_graph, structured=structured),
        structured=structured,
    )
    graph = build_workflow(
        GraphState,
        context_loader=context_loader,
        intent_router=intent_router,
        planner=partial(planner, runtime),
        dispatch=dispatch,
        reduce=reduce,
        evaluator=partial(evaluator, runtime, configured=configured),
        respond=partial(respond, runtime, structured=structured),
        clarify=partial(clarify, runtime),
        hitl=partial(handoff, runtime),
    )
    return await graph.ainvoke(initial, {"recursion_limit": 24})
