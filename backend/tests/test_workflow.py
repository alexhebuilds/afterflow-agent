"""Turn-level controller tests with the application's real PostgreSQL worker."""

import pytest
from sqlalchemy import select
from test_agent import process
from test_api import create, identify

from app.agent.planning import evaluate_plan
from app.agent.workflow import next_step, risk_assessment
from app.db import Delegation, NodeExecution, RunAttempt, Service, SessionLocal


def test_two_ready_knowledge_tasks_run_once_each(client):
    identify(client)
    process(client, create(client, "T2080 充不上电，怎么安装"))
    with SessionLocal() as db:
        nodes = list(db.scalars(select(NodeExecution.node).order_by(NodeExecution.sequence)))
        assert nodes.count("planner") == 2, nodes
        records = list(db.scalars(select(Delegation)))
        assert len(records) == len({r.task_id for r in records}) == 2
        assert all(r.role == "knowledge" and r.status == "completed" for r in records)
        attempt = db.scalar(select(RunAttempt))
        state = attempt.checkpoint["graph_state"]
        assert state["evaluation"]["reason"] == "round_limit"
        assert len(state["blackboard"]["round_steps"]) == 2
        assert len(state["result_refs"]) == 2


@pytest.mark.parametrize("text", ["T2080 冒烟了", "我要人工客服"])
def test_human_route_does_not_launch_tools(client, text):
    identify(client)
    create(client, text)
    with SessionLocal() as db:
        assert db.scalar(select(Service)).handoff
        assert not db.scalar(select(Delegation))


@pytest.mark.parametrize("flag", ["safety", "human_requested"])
def test_detection_inside_graph_hands_off_before_planning(client, monkeypatch, flag):
    from app.agent import graph

    identify(client)
    service = create(client, "T2080 充不上电")
    original = graph.local_understanding

    def detect(text):
        return original(text).model_copy(update={flag: True})

    monkeypatch.setattr(graph, "local_understanding", detect)
    process(client, service)
    with SessionLocal() as db:
        assert db.scalar(select(Service)).handoff
        assert not db.scalar(select(Delegation))
        assert not db.scalar(select(NodeExecution).where(NodeExecution.node == "planner"))


@pytest.mark.parametrize(
    ("updates", "counters", "seconds", "reason"),
    [
        ({"go_clarify": True}, {}, 100, "missing_input"),
        ({"risk": "transactional"}, {}, 100, "restricted"),
        ({"round_no": 2}, {}, 100, "round_limit"),
        ({}, {"transition": 17}, 100, "budget"),
        ({}, {"tool": 8}, 100, "budget"),
        ({}, {"model": 5}, 100, "budget"),
        ({}, {}, 9, "budget"),
    ],
)
def test_stop_conditions(updates, counters, seconds, reason):
    state = {
        "risk": "guidance",
        "round_no": 1,
        "blackboard": {
            "steps": {"knowledge": {"task_id": "first"}},
            "deferred": {"other": "ROLE_BUSY"},
            "result_refs": ["r1"],
        },
        **updates,
    }
    decision = evaluate_plan(state, counters, seconds, True)
    assert decision["reason"] == reason
    assert decision["next"] != "planner"


def test_acknowledging_a_new_product_still_plans():
    state = {"understanding": {"dialogue_act": "acknowledgement"}}
    state.update(risk_assessment(state))
    assert next_step(state) == "respond"
    state["product_confirmed_this_turn"] = True
    assert next_step(state) == "planner"
