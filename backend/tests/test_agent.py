"""Business oracles use explicit synthetic fixtures, never model-generated truth."""

import asyncio
import io
from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select
from test_api import act, create, identify, post, source

from app.agent.domain import (
    delivery_status,
    evaluate_warranty,
    facts,
    put_fact,
    sha,
    warranty_status,
)
from app.config import get_settings
from app.db import (
    CaseOperation,
    CaseProposal,
    CustomerPreference,
    Delegation,
    RuleRun,
    RunAttempt,
    SandboxOrder,
    SandboxOrderLine,
    Service,
    ServiceCase,
    SessionLocal,
    Task,
    now,
)
from app.main import app
from app.model import run_one


def current(client, service):
    return client.get(f"/api/services/{service['service_ref']}").json()


def process(client, service):
    assert asyncio.run(run_one())
    return current(client, service)


def material(client, service, field, value, **kwargs):
    response = post(
        client,
        f"/api/services/{service['service_ref']}/materials",
        {
            "expected_version": service["version"],
            "field": field,
            "value": value,
            **kwargs,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def upload_image(client, service):
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(stream, format="PNG")
    response = client.post(
        f"/api/services/{service['service_ref']}/attachments",
        files={"file": ("proof.png", stream.getvalue(), "image/png")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200
    return response.json()


def order_fixture(delivery="in transit", warranty_end="2027-01-01"):
    with SessionLocal.begin() as db:
        db.add(
            SandboxOrder(
                order_ref="fixture-order",
                data_classification="contract_fixture",
                dataset_sha256="a" * 64,
            )
        )
        db.flush()
        db.add(
            SandboxOrderLine(
                id="fixture-line",
                order_ref="fixture-order",
                source_row=2,
                sku="T2080",
                purchase_date="2026-01-01",
                warranty_end_date=warranty_end,
                tracking_number="fixture-package",
                tracking_status=delivery,
            )
        )


def authorized_service(
    client,
    content="T2080 包裹物流需要补发",
    delivery="in transit",
    warranty_end="2027-01-01",
):
    order_fixture(delivery, warranty_end)
    identify(client)
    service = process(client, create(client, content))
    service = upload_image(client, service)
    proof_id = service["attachments"][0]["id"]
    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    response = post(
        staff,
        f"/api/services/{service['service_ref']}/order-grants",
        {
            "expected_version": service["version"],
            "order_ref": "fixture-order",
            "proof_id": proof_id,
            "verification_note": "已核对隔离测试凭证与主体订单一致",
        },
    )
    assert response.status_code == 200, response.text
    service = response.json()
    service = post(
        staff,
        f"/api/services/{service['service_ref']}/resume-ai",
        {
            "expected_version": service["version"],
            "run_id": service["run"]["run_id"],
            "expected_run_version": service["run"]["run_version"],
        },
    ).json()
    service = process(client, service)
    return service, staff, proof_id


def ready_proposal(client):
    service, staff, proof_id = authorized_service(client)
    service = process(client, material(client, service, "received", "not_received"))
    assert service["action_card"]["field"] == "address"
    service = process(client, material(client, service, "address", "上海市 ***", redacted=True))
    service = process(client, material(client, service, "fault_evidence", proof_id))
    assert service["action_card"]["kind"] == "proposal", service
    return service, staff


def confirm_body(client, service):
    card = service["action_card"]
    response = post(
        client,
        f"/api/services/{service['service_ref']}/confirmation-challenge",
        {
            "expected_version": service["version"],
            "proposal_id": card["id"],
            "proposal_hash": card["hash"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return {
        "expected_version": service["version"],
        "proposal_id": card["id"],
        "proposal_hash": card["hash"],
        "confirmation_token": response.json()["token"],
        "confirmed": True,
    }


def test_product_disambiguation_and_multi_intent_persistence(client):
    identify(client, "buyer")
    service = process(client, create(client, "S1 Pro 坏了，查保修，我想退款"))
    assert service["action_card"]["field"] == "product"
    assert {t["kind"] for t in service["tasks"]} == {"troubleshoot", "policy", "after_sales"}
    assert service["staff"] is None
    staff = TestClient(app)
    identify(staff, "seller")
    staff_view = current(staff, service)
    routes = staff_view["staff"]["service_context"]["routes"]
    assert {route["intent"] for route in routes} == {
        "troubleshoot",
        "policy",
        "after_sales",
    }
    service = process(client, material(client, service, "product", "T8D04"))
    assert service["product"].endswith("T8D04")
    assert service["action_card"] is None
    assert "快速解决" in service["messages"][-1]["content"]
    assert len(service["tasks"]) == 3
    with SessionLocal() as db:
        s = db.scalar(select(Service))
        assert facts(db, s)["product"].value == {"value": "T8D04"}
        assert all(
            task.state["route_decision"]["request_item_id"] == task.state["request_item_id"]
            for task in db.scalars(select(Task).where(Task.origin == "agent"))
        )


def test_product_disambiguation_fast_path_skips_models_and_specialists(client, monkeypatch):
    identify(client, "buyer")
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-test-key")
    monkeypatch.setattr(settings, "llm_model", "configured-test-model")
    calls = []

    async def unexpected_model_call(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("product clarification must not wait for a model")

    monkeypatch.setattr("app.agent.graph.structured", unexpected_model_call)
    service = process(client, create(client, "S1 Pro 坏了，查保修，我想退款"))

    assert service["action_card"]["field"] == "product"
    assert calls == []
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Delegation)) == 0


def test_controlled_product_context_compiles_normalized_request(client):
    identify(client)
    response = post(
        client,
        "/api/services",
        {
            "content": "充不上电，指示灯一直闪烁",
            "product_id": "a085g00000GjKGLAA3",
        },
    )
    assert response.status_code == 201, response.text
    service = process(client, response.json())
    assert service["product"].endswith("T2080")
    assert not service["action_card"] or service["action_card"].get("field") != "product"

    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        normalized = stored.agent_state["normalized_request"]
        assert normalized["schema_version"] == "normalized-request.v1"
        assert normalized["product_context"]["product_id"] == "a085g00000GjKGLAA3"
        assert normalized["product_context"]["pn"] == "T2080"
        assert len(normalized["input_hash"]) == 64
        assert normalized["facts"][0] == {
            "field": "product",
            "raw_value": "a085g00000GjKGLAA3",
            "normalized_value": "T2080",
            "status": "confirmed",
            "evidence_refs": [
                normalized["product_context"]["evidence_ref"],
            ],
        }
        intent = next(item for item in normalized["intents"] if item["intent"] == "troubleshoot")
        assert intent["score_kind"] in {"rank_score", "model_confidence"}
        assert intent["evidence_refs"]
        assert intent["dependencies"] == ["product", "symptom"]
        assert intent["missing_fields"] == []
        task = db.scalar(select(Task).where(Task.kind == "troubleshoot"))
        assert task.state["request_item_id"]
        assert task.state["normalized_request_hash"] == normalized["input_hash"]


def test_controlled_usage_keeps_rag_evidence_separate_from_video_resources(
    client,
    monkeypatch,
):
    monkeypatch.setattr("app.agent.tools.vector_store.query", lambda *_args, **_kwargs: [])
    source()
    identify(client)
    response = post(
        client,
        "/api/services",
        {
            "content": "怎么清洁滤网？",
            "product_id": "a085g00000GjKGLAA3",
        },
    )
    assert response.status_code == 201, response.text

    service = process(client, response.json())
    citations = service["messages"][-1]["citations"]
    video = next(item for item in citations if item["kind"] == "video")
    manual = next(item for item in citations if item["id"] == "official-manual:1")

    assert video["title"] == "eufy Robot Vacuum Omni S1 Pro Cleaning and Maintenance"
    assert video["source_url"].startswith("https://service.eufy.com/")
    assert video["video_url"].startswith("https://www.youtube.com/embed/")
    assert manual["content"].startswith("清洁滤网后")
    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        bindings = stored.agent_state["response"]["claim_evidence_bindings"]
    evidence_refs = {
        evidence_ref for binding in bindings for evidence_ref in binding.get("evidence_refs", [])
    }
    assert manual["id"] in evidence_refs
    assert video["id"] not in evidence_refs


def test_unbound_product_keeps_existing_rag_answer_without_video(client, monkeypatch):
    monkeypatch.setattr("app.agent.tools.vector_store.query", lambda *_args, **_kwargs: [])
    source()
    identify(client)

    service = process(client, create(client, "T2080 怎么清洁滤网"))

    assert service["run"]["run_status"] == "completed"
    citations = service["messages"][-1]["citations"]
    assert any(item["id"] == "official-manual:1" for item in citations)
    assert all(item.get("kind") != "video" for item in citations)


def test_bare_installation_request_asks_one_direction_question(client, monkeypatch):
    monkeypatch.setattr("app.agent.tools.vector_store.query", lambda *_args, **_kwargs: [])
    identify(client)
    response = post(
        client,
        "/api/services",
        {
            "content": "安装",
            "product_id": "a085g00000GjKGLAA3",
        },
    )

    service = process(client, response.json())

    assert service["messages"][-1]["content"] == (
        "你是想自己操作并查看教程，还是希望寻找安装服务？"
    )
    assert service["messages"][-1]["content"].count("？") == 1
    assert service["messages"][-1]["citations"] == []


def test_greeting_and_multiturn_problem_context_are_preserved(client):
    identify(client)
    service = process(client, create(client, "你好"))
    assert service["tasks"] == []
    assert service["action_card"] is None
    assert "你好，我是小序" in service["messages"][-1]["content"]

    response = post(
        client,
        f"/api/services/{service['service_ref']}/messages",
        {
            "content": "T2080 充不上电，指示灯一直闪红灯",
            "expected_version": service["version"],
            "use_images": False,
        },
    )
    assert response.status_code == 200, response.text
    service = process(client, response.json())

    buyer_messages = [item for item in service["messages"] if item["role"] == "buyer"]
    assert [item["content"] for item in buyer_messages] == [
        "你好",
        "T2080 充不上电，指示灯一直闪红灯",
    ]
    diagnostic = next(item for item in service["tasks"] if item["kind"] == "troubleshoot")
    assert "充不上电" in diagnostic["detail"]
    assert "指示灯一直闪红灯" in diagnostic["detail"]
    assert service["title"] == "T2080 充不上电，指示灯一直闪红灯"


def test_small_talk_preserves_current_action_without_reasking(client):
    identify(client)
    service = process(client, create(client, "S1 Pro 坏了"))
    assert service["action_card"]["field"] == "product"
    card_id = service["action_card"]["id"]
    task_detail = service["tasks"][0]["detail"]

    response = post(
        client,
        f"/api/services/{service['service_ref']}/messages",
        {
            "content": "好的",
            "expected_version": service["version"],
            "use_images": False,
        },
    )
    assert response.status_code == 200, response.text
    service = process(client, response.json())

    assert service["action_card"]["id"] == card_id
    assert service["tasks"][0]["detail"] == task_detail
    assert "当前处理步骤已保留" in service["messages"][-1]["content"]
    with SessionLocal() as db:
        stored = db.scalar(select(Service))
        assert stored.agent_state["question_counts"] == {"product": 1}
        assert stored.agent_state["clarification_budget"]["used"] == 1


def test_order_number_is_not_authorization_and_foreign_material_is_denied(client):
    identify(client)
    service = process(client, create(client, "T2080 查物流"))
    service = process(client, material(client, service, "order_ref", "fixture-order"))
    assert service["action_card"]["field"] == "order_access"
    assert "fixture-package" not in str(service)
    outsider = TestClient(app)
    identify(outsider)
    assert (
        post(
            outsider,
            f"/api/services/{service['service_ref']}/materials",
            {
                "expected_version": service["version"],
                "field": "sn",
                "value": "foreign",
            },
        ).status_code
        == 404
    )


def test_sop_step_feedback_is_durable_and_cannot_be_replayed(client):
    identify(client)
    staff = TestClient(app)
    identify(staff, "seller")
    published = publish_fixture_sop(staff)
    assert published["state"] == "published"
    service = process(client, create(client, "T2080 滤网故障"))
    assert service["action_card"]["kind"] == "step", service
    card = service["action_card"]
    body = {
        "expected_version": service["version"],
        "task_id": card["task_id"],
        "step_id": card["step_id"],
        "result": "resolved",
    }
    response = post(client, f"/api/services/{service['service_ref']}/step-feedback", body)
    assert response.status_code == 200, response.text
    service = process(client, response.json())
    assert service["tasks"][0]["status"] == "completed"
    body["expected_version"] = service["version"]
    assert (
        post(client, f"/api/services/{service['service_ref']}/step-feedback", body).status_code
        == 409
    )
    assert act(client, service, "close").status_code == 200


def test_assisted_atomic_confirmation_and_idempotency(client):
    service, staff = ready_proposal(client)
    assert service["action_card"]["review"]["address_summary"] == "上海市 ***"
    assert service["action_card"]["review"]["materials"] == ["proof.png"]
    assert service["action_card"]["review"]["line_id"] == "fixture-line"
    assert "token" not in service["action_card"]
    assert (
        post(
            staff,
            f"/api/services/{service['service_ref']}/confirmation-challenge",
            {
                "expected_version": service["version"],
                "proposal_id": service["action_card"]["id"],
                "proposal_hash": service["action_card"]["hash"],
            },
        ).status_code
        == 403
    )
    task = next(t for t in service["tasks"] if t["kind"] == "after_sales")
    assert act(client, service, "confirm", task_id=task["id"]).status_code == 409
    assert act(client, service, "cancel_task", task_id=task["id"]).status_code == 409
    body = confirm_body(client, service)
    old_token = body["confirmation_token"]
    body = confirm_body(client, service)
    assert old_token != body["confirmation_token"]
    old_body = {**body, "confirmation_token": old_token}
    assert (
        post(client, f"/api/services/{service['service_ref']}/confirm-case", old_body).status_code
        == 409
    )
    with SessionLocal() as db:
        assert body["confirmation_token"] not in str(db.scalar(select(Service)).agent_state)
    key = str(uuid4())
    response = post(client, f"/api/services/{service['service_ref']}/confirm-case", body, key)
    assert response.status_code == 200, response.text
    registered = response.json()
    assert registered["case_status"] == "recorded"
    assert registered["handoff_status"] == "queued"
    assert registered["cases"][0]["case_ref"].startswith("LOCAL-CASE-")
    assert registered["action_card"] is None
    assert (
        post(client, f"/api/services/{service['service_ref']}/confirm-case", body, key).status_code
        == 200
    )
    assert act(client, registered, "close").status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ServiceCase)) == 1
        assert db.scalar(select(func.count()).select_from(CaseOperation)) == 1
        assert db.scalar(select(CaseProposal)).consumed is True
        assert set(db.scalars(select(Delegation.role))) == {"order", "rule"}
    reviewed = post(
        staff,
        f"/api/services/{service['service_ref']}/case-review",
        {
            "expected_version": registered["version"],
            "case_id": registered["cases"][0]["id"],
            "case_version": 1,
            "action": "claim",
            "note": "领取登记单并复核材料",
        },
    ).json()
    assert reviewed["case_status"] == "human_reviewing"
    assert (
        reviewed["staff"]["lease_active"] is False
    )  # Business claiming does not grant send rights.
    requested = post(
        staff,
        f"/api/services/{service['service_ref']}/case-review",
        {
            "expected_version": reviewed["version"],
            "case_id": reviewed["cases"][0]["id"],
            "case_version": reviewed["cases"][0]["version"],
            "action": "request_material",
            "note": "请补充可看清包裹信息的购买凭证",
        },
    )
    assert requested.status_code == 200
    assert current(client, service)["cases"][0]["latest_note"] == "请补充可看清包裹信息的购买凭证"


@pytest.mark.parametrize("change", ["product", "expiry", "token"])
def test_stale_or_forged_confirmation_cannot_register(client, change):
    service, _staff = ready_proposal(client)
    body = confirm_body(client, service)
    if change == "product":
        service = material(client, service, "product", "T8D04")
        body["expected_version"] = service["version"]
    elif change == "expiry":
        with SessionLocal.begin() as db:
            db.get(CaseProposal, body["proposal_id"]).expires = now() - timedelta(seconds=1)
    else:
        body["confirmation_token"] = "x" * 32
    response = post(client, f"/api/services/{service['service_ref']}/confirm-case", body)
    assert response.status_code == 409, response.text
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ServiceCase)) == 0


def test_delivered_replenishment_is_rejected(client):
    service, _staff, _proof = authorized_service(client, delivery="delivered")
    assert service["cases"] == []
    assert next(t for t in service["tasks"] if t["kind"] == "after_sales")["status"] == "rejected"
    assert "不支持" in service["next_action"]


def test_cancel_retry_preserves_message_and_attempt_archive(client):
    identify(client)
    service = create(client, "S1 Pro 怎么使用")
    body = {
        "expected_version": service["version"],
        "run_id": service["run"]["run_id"],
        "expected_run_version": service["run"]["run_version"],
    }
    response = post(client, f"/api/services/{service['service_ref']}/cancel-run", body)
    assert response.status_code == 200
    service = response.json()
    assert service["run"]["run_status"] == "cancelled"
    body["expected_version"] = service["version"]
    service = post(client, f"/api/services/{service['service_ref']}/retry-run", body).json()
    service = process(client, service)
    assert len([m for m in service["messages"] if m["role"] == "buyer"]) == 1
    assert (
        client.get(
            f"/api/services/{service['service_ref']}/runs/{body['run_id']}/archive"
        ).status_code
        == 403
    )
    staff = TestClient(app)
    identify(staff, "seller")
    archive = staff.get(
        f"/api/services/{service['service_ref']}/runs/{body['run_id']}/archive"
    ).json()
    assert archive["replay_contract"] == {
        "schema_version": "recorded-replay.v1",
        "execution_allowed": False,
        "source": "persisted_node_snapshots",
        "snapshot_count": len(archive["nodes"]),
    }
    assert any(
        node["state_ref"].get("snapshot_verified")
        and node["state_ref"].get("normalized_request", {}).get("input_hash")
        for node in archive["nodes"]
    )
    with SessionLocal() as db:
        attempt = db.scalar(
            select(RunAttempt)
            .where(RunAttempt.run_id == body["run_id"])
            .order_by(RunAttempt.version.desc())
        )
        assert attempt.checkpoint["schema_version"] == "graph-checkpoint.v1"
        assert attempt.checkpoint["graph_state_sha256"] == sha(attempt.checkpoint["graph_state"])
    manifest = archive["attempts"][0]
    expected_sha = manifest.pop("sha256")
    assert sha(manifest) == expected_sha
    assert "怎么使用" not in str(manifest)
    assert manifest["counters"]["transition"] <= 24


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("delivered", "delivered"),
        ("not delivered", "not_delivered"),
        (None, "unknown"),
        ("Delivered?", "unknown"),
        ("tracking parse error", "unknown"),
    ],
)
def test_delivery_normalization_never_guesses(raw, expected):
    assert delivery_status(raw) == expected


def test_warranty_boundary_unknown_and_expired():
    line = {"purchase_date": "2026-01-01", "warranty_end_date": "2026-10-11"}
    assert warranty_status(line, date(2026, 10, 11)) == "valid"
    assert warranty_status(line, date(2026, 10, 12)) == "expired"
    assert warranty_status({**line, "purchase_date": None}) == "unknown"
    decision = evaluate_warranty(line, date(2026, 10, 12), evidence_refs=["order-1"])
    assert decision.status == "expired"
    assert decision.reason_codes == ["WARRANTY_EXPIRED"]
    assert decision.evidence_refs == ["order-1"]


def test_policy_warranty_result_is_structured_and_reused(client):
    service, _staff, _proof_id = authorized_service(client, "T2080 保修核验")
    assert "仍在保修期内" in service["next_action"]
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        task = db.scalar(select(Task).where(Task.session_id == stored.id, Task.kind == "policy"))
        assert task.state["rule"]["warranty"]["status"] == "valid"
        assert task.state["rule"]["warranty"]["reason_codes"] == ["WARRANTY_VALID"]
        # One rule run before order access and one after verified lookup. The response
        # renderer must reuse the second result instead of recording it again.
        assert (
            db.scalar(select(func.count()).select_from(RuleRun).where(RuleRun.task_id == task.id))
            == 2
        )


def test_repair_request_preserves_warranty_and_routes_to_staff(client):
    service, _staff, _proof_id = authorized_service(client, "T2080 申请寄修")
    assert service["handoff"] is True
    assert "寄修" in service["next_action"]
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        task = db.scalar(
            select(Task).where(Task.session_id == stored.id, Task.kind == "after_sales")
        )
        assert task.state["action"] == "repair"
        assert task.state["rule"]["warranty"]["status"] == "valid"
        assert task.state["rule"]["reason_codes"] == ["REPAIR_POLICY_REVIEW_REQUIRED"]


def test_expired_policy_result_explains_the_safe_next_step(client):
    service, _staff, _proof_id = authorized_service(
        client,
        "T2080 保修核验",
        warranty_end="2026-01-02",
    )
    assert "超过保修截止日期" in service["next_action"]
    assert "工作人员评估可用方案" in service["next_action"]
    assert service["handoff"] is False


def publish_fixture_sop(staff):
    source()
    response = post(
        staff,
        "/api/staff/sops",
        {
            "product": "T2080",
            "title": "滤网干燥核验",
            "symptoms": ["滤网"],
            "source_ids": ["official-manual"],
            "steps": [
                {
                    "instruction": "等待滤网完全干燥后再安装。",
                    "expected_observation": "滤网完全干燥",
                    "stop_condition": "无法安全操作时停止",
                    "source_id": "official-manual",
                }
            ],
        },
    )
    assert response.status_code == 200
    draft = response.json()
    assert draft["state"] == "draft"
    assert (
        post(
            staff,
            f"/api/staff/sops/{draft['id']}/review",
            {
                "expected_version": draft["version"],
                "decision": "approve",
                "note": "创建人与审核人不能相同",
            },
        ).status_code
        == 409
    )
    reviewer = TestClient(app)
    identify(reviewer, "seller")
    response = post(
        reviewer,
        f"/api/staff/sops/{draft['id']}/review",
        {
            "expected_version": draft["version"],
            "decision": "approve",
            "note": "已复核来源、步骤和安全停止条件",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("invalidate", [False, True])
def test_replacement_requires_completed_current_published_sop(client, invalidate):
    staff = TestClient(app)
    identify(staff, "seller")
    publish_fixture_sop(staff)
    service, _staff, proof_id = authorized_service(client, "T2080 滤网故障申请换货")
    card = service["action_card"]
    assert card["kind"] == "step"
    with SessionLocal() as db:
        task = db.get(Task, card["task_id"])
        hypothesis = task.state["diagnostic_hypotheses"][0]
        assert hypothesis["status"] == "open"
        assert hypothesis["score_kind"] == "rank_score"
        assert hypothesis["calibration_version"] is None
        assert hypothesis["supporting_evidence_refs"]
        assert hypothesis["contradicting_evidence_refs"] == []
        assert hypothesis["next_test_ids"] == [card["step_id"]]
    response = post(
        client,
        f"/api/services/{service['service_ref']}/step-feedback",
        {
            "expected_version": service["version"],
            "task_id": card["task_id"],
            "step_id": card["step_id"],
            "result": "not_resolved",
        },
    )
    service = process(client, response.json())
    with SessionLocal() as db:
        task = db.get(Task, card["task_id"])
        hypothesis = task.state["diagnostic_hypotheses"][0]
        assert hypothesis["status"] == "needs_expert"
        assert hypothesis["contradicting_evidence_refs"][0].startswith("command:")
        assert hypothesis["next_test_ids"] == []
    for field, data in [
        ("address", "上海市 ***"),
        ("fault_evidence", proof_id),
        ("sn", "fixture-sn"),
    ]:
        service = process(
            client, material(client, service, field, data, redacted=field == "address")
        )
    assert service["action_card"]["kind"] == "proposal"
    body = confirm_body(client, service)
    if invalidate:
        from app.db import Document

        with SessionLocal.begin() as db:
            db.get(Document, "official-manual").sha256 = "b" * 64
    response = post(client, f"/api/services/{service['service_ref']}/confirm-case", body)
    assert response.status_code == (409 if invalidate else 200), response.text
    if not invalidate:
        assert response.json()["cases"][0]["action_type"] == "replacement"
        assert response.json()["case_status"] == "recorded"


def test_replacement_competition_sandbox_reaches_verified_completion(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "case_integration_mode", "sandbox")
    staff = TestClient(app)
    identify(staff, "seller")
    publish_fixture_sop(staff)
    service, staff, proof_id = authorized_service(client, "T2080 滤网故障仍未恢复，申请换货")
    card = service["action_card"]
    service = process(
        client,
        post(
            client,
            f"/api/services/{service['service_ref']}/step-feedback",
            {
                "expected_version": service["version"],
                "task_id": card["task_id"],
                "step_id": card["step_id"],
                "result": "not_resolved",
            },
        ).json(),
    )
    for field, data in [
        ("address", "上海市 ***"),
        ("fault_evidence", proof_id),
        ("sn", "fixture-sn"),
    ]:
        service = process(
            client,
            material(
                client,
                service,
                field,
                data,
                redacted=field == "address",
            ),
        )
    assert service["action_card"]["review"]["integration_mode"] == "sandbox"
    registered = post(
        client,
        f"/api/services/{service['service_ref']}/confirm-case",
        confirm_body(client, service),
    ).json()
    case = registered["cases"][0]
    assert case["case_ref"].startswith("SANDBOX-CASE-")
    assert case["status"] == "accepted"
    assert registered["handoff"] is False
    claimed = post(
        staff,
        f"/api/services/{service['service_ref']}/case-review",
        {
            "expected_version": registered["version"],
            "case_id": case["id"],
            "case_version": case["version"],
            "action": "claim",
            "note": "领取赛事沙箱换货单并核验已冻结材料",
        },
    ).json()
    case = claimed["cases"][0]
    assert case["status"] == "accepted"
    started = post(
        staff,
        f"/api/services/{service['service_ref']}/cases/{case['id']}/sandbox-transition",
        {
            "expected_version": claimed["version"],
            "case_id": case["id"],
            "case_version": case["version"],
            "transition": "start_fulfillment",
            "note": "赛事沙箱已分配替换机并开始履约",
        },
    ).json()
    assert started["case_status"] == "in_progress"
    case = started["cases"][0]
    completed = post(
        staff,
        f"/api/services/{service['service_ref']}/cases/{case['id']}/sandbox-transition",
        {
            "expected_version": started["version"],
            "case_id": case["id"],
            "case_version": case["version"],
            "transition": "complete",
            "note": "赛事沙箱已生成换货完成回执",
        },
    ).json()
    assert completed["case_status"] == "completed"
    assert completed["automation_outcome"] == "case_submitted"
    assert next(
        task for task in completed["tasks"] if task["kind"] == "after_sales"
    )["status"] == "completed"
    with SessionLocal() as db:
        operation = db.scalar(select(CaseOperation))
        stored_case = db.scalar(select(ServiceCase))
        assert operation.status == "succeeded"
        assert [event["status"] for event in operation.confirmation["events"]] == [
            "accepted",
            "in_progress",
            "completed",
        ]
        assert stored_case.result["provider_event_id"].startswith("sandbox-event-")
        assert stored_case.result["verified_at"]


def test_staff_verified_unauthorized_dealer_reaches_seller_referred(client):
    identify(client)
    service = process(client, create(client, "T2080 是经销商购买的，我要申请换货"))
    service = upload_image(client, service)
    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    verified = post(
        staff,
        f"/api/services/{service['service_ref']}/verify-purchase",
        {
            "expected_version": service["version"],
            "proof_id": service["attachments"][0]["id"],
            "product": "T2080",
            "country": "US",
            "seller_name": "Unlisted Fixture Seller",
            "purchase_date": "2026-01-01",
            "dealer_authorization": "unauthorized",
            "verification_note": "已由工作人员核对渠道凭证并确认不在授权范围",
        },
    ).json()
    resumed = post(
        staff,
        f"/api/services/{service['service_ref']}/resume-ai",
        {
            "expected_version": verified["version"],
            "run_id": verified["run"]["run_id"],
            "expected_run_version": verified["run"]["run_version"],
        },
    ).json()
    result = process(client, resumed)
    assert result["automation_outcome"] == "seller_referred"
    assert "原销售商" in result["next_action"]
    assert result["case_status"] == "none"
    assert (
        next(task for task in result["tasks"] if task["kind"] == "after_sales")["status"]
        == "rejected"
    )


def test_refund_asks_reason_once_and_allows_immediate_skip(client):
    identify(client)
    service = process(client, create(client, "T2080 我要退款"))
    assert "主要退货原因" in service["messages"][-1]["content"]
    assert service["action_card"] is None

    response = post(
        client,
        f"/api/services/{service['service_ref']}/messages",
        {
            "content": "不用排查，继续退货",
            "expected_version": service["version"],
            "use_images": False,
        },
    )
    assert response.status_code == 200, response.text
    service = process(client, response.json())
    assert service["action_card"]["field"] == "order_ref"


def test_refund_missing_policy_only_records_manual_request(client):
    service, _staff, proof_id = authorized_service(client, "T2080 我想直接退款")
    for field, data in [
        ("address", "上海市 ***"),
        ("fault_evidence", proof_id),
        ("sn", "fixture-sn"),
    ]:
        service = process(
            client, material(client, service, field, data, redacted=field == "address")
        )
    assert service["action_card"]["action"] == "refund"
    assert "待人工审核" in service["action_card"]["summary"]
    response = post(
        client,
        f"/api/services/{service['service_ref']}/confirm-case",
        confirm_body(client, service),
    )
    assert response.status_code == 200
    assert response.json()["case_status"] == "recorded"
    assert "退款成功" not in str(response.json())


def test_parallel_confirmations_register_one_case(client):
    from concurrent.futures import ThreadPoolExecutor

    service, _staff = ready_proposal(client)
    body = confirm_body(client, service)
    second = TestClient(app)
    second.cookies.update(client.cookies)
    second.headers.update({"X-CSRF-Token": client.headers["X-CSRF-Token"]})
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda c: post(c, f"/api/services/{service['service_ref']}/confirm-case", body),
                [client, second],
            )
        )
    assert sorted(r.status_code for r in results) == [200, 409]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ServiceCase)) == 1


def test_repeated_untried_step_escalates_and_expired_human_lease_stays_human(client):
    from app.model import expire_human_leases

    identify(client)
    staff = TestClient(app)
    identify(staff, "seller")
    publish_fixture_sop(staff)
    service = process(client, create(client, "T2080 滤网故障"))
    for _ in range(2):
        card = service["action_card"]
        response = post(
            client,
            f"/api/services/{service['service_ref']}/step-feedback",
            {
                "expected_version": service["version"],
                "task_id": card["task_id"],
                "step_id": card["step_id"],
                "result": "not_tried",
            },
        )
        service = response.json()
        if not service["handoff"]:
            service = process(client, service)
    assert service["handoff_status"] == "queued"
    service = act(staff, service, "takeover").json()
    with SessionLocal.begin() as db:
        db.scalar(select(Service)).lease_until = now() - timedelta(seconds=1)
    expire_human_leases()
    service = current(client, service)
    assert service["handoff_status"] == "queued"
    assert service["action_card"] is None
    assert act(staff, service, "renew").status_code == 409


def test_channel_purchase_keeps_unknown_warranty_and_dealer_separate(client):
    from app.db import AuthorizedDealer

    identify(client)
    service = process(client, create(client, "T2080 保修核验"))
    service = upload_image(client, service)
    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    with SessionLocal.begin() as db:
        db.add(
            AuthorizedDealer(
                id="dealer-fixture",
                country="US",
                canonical_name="Fixture Seller",
                casefold_name="fixture seller",
                normalized_name="Fixture Seller",
                match_policy="exact",
                dataset_sha256="a" * 64,
            )
        )
    response = post(
        staff,
        f"/api/services/{service['service_ref']}/verify-purchase",
        {
            "expected_version": service["version"],
            "proof_id": service["attachments"][0]["id"],
            "product": "T2080",
            "country": "US",
            "seller_name": "Fixture Seller",
            "purchase_date": "2026-01-01",
            "verification_note": "已核对购买凭证中的购买日期",
        },
    )
    assert response.status_code == 200, response.text
    service = response.json()
    service = post(
        staff,
        f"/api/services/{service['service_ref']}/resume-ai",
        {
            "expected_version": service["version"],
            "run_id": service["run"]["run_id"],
            "expected_run_version": service["run"]["run_version"],
        },
    ).json()
    service = process(client, service)
    assert "无法核实" in service["next_action"]
    assert not any(t["status"] == "completed" for t in service["tasks"])


def test_dealer_card_prefills_service_evidence_and_only_remembers_allowed_preferences(client):
    identity = identify(client)
    preference = client.put(
        "/api/preferences",
        json={"key": "region", "value": {"country": "US"}, "consent": True},
    )
    assert preference.status_code == 200, preference.text
    service = process(client, create(client, "T2080 我要申请换货"))
    service = process(client, material(client, service, "order_ref", "missing-order"))
    service = upload_image(client, service)
    proof_id = service["attachments"][0]["id"]
    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        put_fact(
            db,
            stored,
            "seller",
            "Fixture Dealer",
            "fixture:invoice",
            kind="model_inference",
            status="inferred",
        )
        put_fact(
            db,
            stored,
            "purchase_date",
            "2026-01-01",
            "fixture:invoice",
            kind="model_inference",
            status="inferred",
        )

    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    granted = post(
        staff,
        f"/api/services/{service['service_ref']}/order-grants",
        {
            "expected_version": service["version"],
            "order_ref": "missing-order",
            "proof_id": proof_id,
            "verification_note": "已核对测试购买凭证与当前买家主体一致",
        },
    )
    assert granted.status_code == 200, granted.text
    service = granted.json()
    resumed = post(
        staff,
        f"/api/services/{service['service_ref']}/resume-ai",
        {
            "expected_version": service["version"],
            "run_id": service["run"]["run_id"],
            "expected_run_version": service["run"]["run_version"],
        },
    )
    assert resumed.status_code == 200, resumed.text
    service = process(client, resumed.json())

    card = service["action_card"]
    assert card["kind"] == "dealer"
    fields = {item["name"]: item for item in card["fields"]}
    assert fields["product"]["value"] == "T2080"
    assert fields["product"]["status"] == "confirmed"
    assert fields["order_ref"]["value"] == "missing-order"
    assert fields["country"]["value"] == "US"
    assert fields["country"]["status"] == "suggested"
    assert fields["country"]["source"] == "saved_preference"
    assert fields["seller"]["value"] == "Fixture Dealer"
    assert fields["seller"]["status"] == "suggested"
    assert fields["purchase_date"]["value"] == "2026-01-01"
    assert fields["purchase_date"]["status"] == "suggested"
    assert fields["purchase_proof"]["value"] == proof_id
    assert fields["purchase_proof"]["status"] == "confirmed"

    confirmed = post(
        client,
        f"/api/services/{service['service_ref']}/dealer-intake",
        {
            "expected_version": service["version"],
            "card_id": card["id"],
            "country": "US",
            "seller_name": "Fixture Dealer",
            "purchase_date": "2026-01-01",
            "proof_id": proof_id,
            "remember_region": True,
            "remember_product": True,
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        stored_facts = facts(db, stored)
        for field in ("country", "seller", "purchase_date", "purchase_proof"):
            assert stored_facts[field].status == "confirmed"
        preferences = {
            item.key: item.value
            for item in db.scalars(
                select(CustomerPreference).where(CustomerPreference.owner == identity["user_id"])
            )
        }
        assert preferences == {
            "region": {"country": "US"},
            "recent_product": {"product_number": "T2080"},
        }


def pending_purchase_review_service(client):
    order_fixture()
    identify(client)
    service = create(client, "T2080 我要换货")
    service = material(client, service, "order_ref", "fixture-order")
    service = upload_image(client, service)
    proof_id = service["attachments"][0]["id"]
    service = material(client, service, "purchase_proof", proof_id)
    return service, proof_id


def test_staff_can_approve_purchase_proof_without_taking_over_conversation(client):
    service, proof_id = pending_purchase_review_service(client)
    staff = TestClient(app)
    identify(staff, "seller")

    queued = staff.get("/api/staff/services").json()
    summary = next(item for item in queued if item["service_ref"] == service["service_ref"])
    assert summary["purchase_review"]["status"] == "pending"
    assert summary["handoff"] is False

    approved = post(
        staff,
        f"/api/services/{service['service_ref']}/order-grants",
        {
            "expected_version": service["version"],
            "order_ref": "fixture-order",
            "proof_id": proof_id,
            "verification_note": "后台已核对凭证与订单主体一致",
        },
    )
    assert approved.status_code == 200, approved.text
    detail = approved.json()
    assert detail["handoff"] is False
    assert detail["can_reply"] is False
    assert detail["staff"]["purchase_review"]["status"] == "approved"
    assert detail["run"]["run_status"] == "pending"
    assert any("后台核验已通过" in item["content"] for item in detail["messages"])


def test_staff_can_request_more_purchase_material_without_taking_over(client):
    service, proof_id = pending_purchase_review_service(client)
    staff = TestClient(app)
    identify(staff, "seller")

    reviewed = post(
        staff,
        f"/api/services/{service['service_ref']}/purchase-review",
        {
            "expected_version": service["version"],
            "proof_id": proof_id,
            "action": "request_material",
            "note": "请补充包含订单号和购买日期的完整截图",
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    detail = reviewed.json()
    assert detail["handoff"] is False
    assert detail["status"] == "waiting_user"
    assert detail["staff"]["purchase_review"]["status"] == "needs_more"
    assert detail["action_card"]["field"] == "purchase_proof"
    assert "订单号和购买日期" in detail["messages"][-1]["content"]
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        assert facts(db, stored)["purchase_proof"].status == "missing"
