"""Model-driven clarification node (clarify.v1): understanding or retrieval gaps
route to an option card / free-text form instead of a silent handoff."""

import asyncio

import pytest
from sqlalchemy import func, select
from test_api import identify, post

from app.agent.domain import facts
from app.agent.schemas import (
    ClarificationOption,
    ClarificationRequest,
    ExpertPlan,
    IntentCandidate,
    KnowledgeSelection,
    QAAcceptance,
    Understanding,
)
from app.config import get_settings
from app.db import Delegation, Service, SessionLocal
from app.model import run_one


def current(client, service):
    return client.get(f"/api/services/{service['service_ref']}").json()


def process(client, service):
    assert asyncio.run(run_one())
    return current(client, service)


def material(client, service, field, value):
    response = post(
        client,
        f"/api/services/{service['service_ref']}/materials",
        {
            "expected_version": service["version"],
            "field": field,
            "value": value,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def delegation_count():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Delegation))


def configured_model(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "clarify-test")
    monkeypatch.setattr(settings, "llm_model", "clarify-test")


def create_service(client, content="T2080 充不上电，指示灯一直闪"):
    response = post(
        client,
        "/api/services",
        {"content": content, "product_id": "a085g00000GjKGLAA3"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def build_fake(missing_fields, *, clarify=True, clarify_field="error_code"):
    """Schema-dispatched fake model. missing_fields shrink as facts get confirmed,
    mimicking a real model that stops asking once the gap is filled."""
    calls = []

    async def fake(schema, _instruction, data, _runtime, images=(), videos=(), **_kwargs):
        name = schema.__name__
        calls.append(name)
        if name == "Understanding":
            confirmed = {
                key for key, item in (data.get("confirmed_facts") or {}).items() if item
            }
            missing = [field for field in missing_fields if field not in confirmed]
            return Understanding(
                intents=[IntentCandidate(intent="unknown")],
                symptom=str(data.get("message") or "")[:2000],
                dialogue_act="issue",
                missing_info=missing,
            )
        if name == "ClarificationRequest":
            if not fake.clarify:
                return ClarificationRequest(needs_clarification=False)
            field = fake.clarify_field
            return ClarificationRequest(
                needs_clarification=True,
                field=field,
                question={
                    "error_code": "请提供设备上显示的故障代码。",
                    "part": "请说明这次问题涉及哪个部件或配件。",
                    "symptom": "请补充描述设备出现的问题现象。",
                    "other": "请补充说明所需的信息。",
                }[field],
                options=(
                    [ClarificationOption(value="E23", label="E23")]
                    if field == "error_code"
                    else []
                ),
            )
        if name == "ExpertPlan":
            return ExpertPlan(tool_id="retrieve_knowledge")
        if name == "KnowledgeSelection":
            return KnowledgeSelection(source_ids=[], sop_id=None)
        if name == "QAAcceptance":
            return QAAcceptance(matches=False, confidence_bps=0, answer="")
        raise AssertionError(f"unexpected model schema {name}")

    fake.clarify = clarify
    fake.clarify_field = clarify_field
    fake.calls = calls
    return fake


def test_understanding_gap_asks_one_field_card_before_dispatch(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake(["error_code"])
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))

    card = service["action_card"]
    assert card["kind"] == "field"
    assert card["field"] == "error_code"
    assert card["question"] == "请提供设备上显示的故障代码。"
    assert card["options"][0]["value"] == "E23"
    assert service["messages"][-1]["content"] == "请提供设备上显示的故障代码。"
    assert service["handoff"] is False
    assert delegation_count() == 0  # clarify reached END before dispatch
    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        assert stored.agent_state["question_counts"] == {"error_code": 1}
        assert stored.agent_state["response"]["response_type"] == "clarification"


def test_understanding_gap_rejected_falls_through_to_dispatch(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake(["error_code"], clarify=False)
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))

    assert "ClarificationRequest" in fake.calls
    assert delegation_count() >= 1
    assert service["handoff"] is True
    assert not service["action_card"] or service["action_card"].get("field") != "error_code"


def test_retrieval_miss_asks_clarification_instead_of_handoff(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake([], clarify=True, clarify_field="error_code")
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))

    card = service["action_card"]
    assert card["kind"] == "field"
    assert card["field"] == "error_code"
    assert card["question"] == "请提供设备上显示的故障代码。"
    assert service["handoff"] is False
    assert delegation_count() >= 1  # dispatch ran, then reduce routed to clarify


def test_retrieval_miss_without_model_approval_keeps_handoff(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake([], clarify=False)
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))

    assert fake.calls.count("ClarificationRequest") == 1
    assert service["handoff"] is True
    assert "工作人员" in service["next_action"]


def test_free_text_material_submission_resumes_into_dispatch(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake(["error_code"])
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))
    assert service["action_card"]["field"] == "error_code"

    fake.clarify = False
    service = process(client, material(client, service, "error_code", "E23"))

    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        assert facts(db, stored)["error_code"].value == {"value": "E23"}
        assert stored.agent_state["question_counts"]["error_code"] == 1
        assert stored.agent_state["clarification_budget"]["used"] == 1
    assert delegation_count() >= 1  # entered dispatch after the gap was filled
    assert not service["action_card"] or service["action_card"].get("field") != "error_code"


def test_clarification_rounds_limit_prevents_repeated_asking(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake(["error_code"])
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = create_service(client)
    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service))
        stored.agent_state = {
            **stored.agent_state,
            "question_counts": {"error_code": 2},
        }
    service = process(client, service)

    assert "ClarificationRequest" not in fake.calls
    assert service["handoff"] is True
    assert service["action_card"] is None


def test_same_gap_shares_budget_across_turns_and_unrelated_answers_do_not_refund(
    client,
    monkeypatch,
):
    configured_model(monkeypatch)
    fake = build_fake(["error_code"])
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)

    service = process(client, create_service(client))
    assert service["action_card"]["field"] == "error_code"

    service = process(client, material(client, service, "part", "滚刷"))
    assert service["action_card"]["field"] == "error_code"

    clarification_calls = fake.calls.count("ClarificationRequest")
    service = process(client, material(client, service, "symptom", "仍然闪烁"))
    assert fake.calls.count("ClarificationRequest") == clarification_calls
    assert service["handoff"] is True
    assert service["action_card"] is None

    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        budget = stored.agent_state["clarification_budget"]
        assert budget["used"] == budget["limit"] == 2
        assert budget["by_field"] == {"error_code": 2}
        assert [item["source"] for item in budget["attempts"]] == [
            "understanding",
            "understanding",
        ]


def test_product_card_obeys_legacy_budget_for_the_same_gap(client, monkeypatch):
    configured_model(monkeypatch)
    fake = build_fake([], clarify=False)
    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    response = post(client, "/api/services", {"content": "设备有问题，但我不知道型号"})
    assert response.status_code == 201
    service = response.json()
    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service))
        stored.agent_state = {
            **stored.agent_state,
            "question_counts": {"product": 2},
        }

    service = process(client, service)
    assert service["handoff"] is True
    assert service["action_card"] is None
    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        assert stored.agent_state["question_counts"] == {"product": 2}


def test_greeting_never_triggers_model_clarification(client, monkeypatch):
    configured_model(monkeypatch)
    calls = []

    async def fake(schema, _instruction, data, _runtime, images=(), videos=(), **_kwargs):
        calls.append(schema.__name__)
        return Understanding(
            intents=[IntentCandidate(intent="unknown")],
            symptom=str(data.get("message") or "")[:2000],
            dialogue_act="greeting",
            missing_info=["error_code"],
        )

    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client, "你好"))

    assert "ClarificationRequest" not in calls
    assert "你好，我是小序" in service["messages"][-1]["content"]


@pytest.mark.parametrize("flag", ["safety", "human_requested"])
def test_safety_and_human_request_skip_model_clarification(client, monkeypatch, flag):
    configured_model(monkeypatch)
    calls = []

    async def fake(schema, _instruction, data, _runtime, images=(), videos=(), **_kwargs):
        calls.append(schema.__name__)
        return Understanding(
            intents=[IntentCandidate(intent="unknown")],
            symptom="T2080 冒烟有危险" if flag == "safety" else "T2080 转人工客服",
            dialogue_act="issue",
            missing_info=["error_code"],
            **{flag: True},
        )

    monkeypatch.setattr("app.agent.graph.structured", fake)
    identify(client)
    service = process(client, create_service(client))

    assert "ClarificationRequest" not in calls
    assert service["handoff"] is True
    assert service["action_card"] is None
