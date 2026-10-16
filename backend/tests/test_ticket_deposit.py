"""工单沉淀节点端到端测试：脱敏、权限过滤、多工单拆分、必填跳过、可检索、回滚。"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import create, identify, post

import app.agent.ticket_deposit as td
from app.agent.ticket_deposit import TicketExtractionBatch, TicketExtractionItem
from app.config import get_settings
from app.db import Chunk, Document, Message, Service, SessionLocal, Task
from app.knowledge import retrieve_with_diagnostics
from app.main import app


@pytest.fixture(autouse=True)
def no_real_embeddings(monkeypatch):
    """测试不加载真实 bge-m3：向量索引失败被节点设计吞掉，PG 才是断言的事实来源。"""
    from app import vector_store

    monkeypatch.setattr(get_settings(), "embedding_model_path", "/nonexistent/bge-m3")
    monkeypatch.setattr(vector_store, "_embedder", None)


def staff_client():
    staff = TestClient(app)
    identify(staff, "seller")
    return staff


def deposit_path(ref, action=""):
    return f"/api/services/{ref}/ticket-deposit" + (f"/{action}" if action else "")


def seed_human_reply(ref, content):
    with SessionLocal.begin() as db:
        service = db.scalar(select(Service).where(Service.service_ref == ref))
        db.add(Message(session_id=service.id, role="human", content=content))


def seed_agent_task(ref, kind):
    with SessionLocal.begin() as db:
        service = db.scalar(select(Service).where(Service.service_ref == ref))
        db.add(
            Task(
                session_id=service.id,
                kind=kind,
                origin="agent",
                title=kind,
                detail="",
                status="in_progress",
            )
        )


def ticket_doc(ref, index):
    with SessionLocal() as db:
        return (
            db.get(Document, f"agent-ticket-{ref}-{index}"),
            db.get(Chunk, f"agent-ticket-{ref}-{index}-1"),
        )


def agent_ticket_count(ref):
    with SessionLocal() as db:
        return len(
            list(
                db.scalars(
                    select(Document).where(
                        Document.id.like(f"agent-ticket-{ref}-%"),
                        Document.kind == "agent_ticket",
                    )
                )
            )
        )


def run(staff, ref, supplements=None, key=None):
    response = post(
        staff,
        deposit_path(ref, "run"),
        {"supplements": supplements or {}},
        key,
    )
    assert response.status_code == 200, response.text
    return response.json()


def retrieval(query, product=""):
    with SessionLocal() as db:
        return retrieve_with_diagnostics(db, query, limit=5, product=product)


def test_deposit_without_human_answer_is_skipped(client):
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响")
    staff = staff_client()
    payload = run(staff, service["service_ref"])
    assert payload["status"] == "skipped"
    assert payload["reason"] == "NO_HUMAN_ANSWER"
    view = staff.get(deposit_path(service["service_ref"]))
    assert view.status_code == 200
    assert view.json()["status"] == "none"
    assert agent_ticket_count(service["service_ref"]) == 0


def test_permission_only_conversations_are_never_deposited(client):
    identify(client)
    staff = staff_client()
    # 权限类任务 + 退款话题，无任何知识类信号
    service = create(client, "我要求退款，并且订单归属有问题")
    seed_agent_task(service["service_ref"], "after_sales")
    seed_human_reply(service["service_ref"], "好的，我们核实后为您办理退款。")
    payload = run(staff, service["service_ref"])
    assert payload["status"] == "skipped"
    assert payload["reason"] == "PERMISSION_SCOPE_ONLY"
    assert agent_ticket_count(service["service_ref"]) == 0
    # 话题级拦截：无任务，但内容整体属于退款
    plain = create(client, "请给我退款")
    seed_human_reply(plain["service_ref"], "已为您登记退款申请，3个工作日内到账。")
    payload = run(staff, plain["service_ref"])
    assert payload["status"] == "skipped"
    assert payload["reason"] == "PERMISSION_SCOPE_ONLY"
    assert agent_ticket_count(plain["service_ref"]) == 0


def test_run_redacts_pii_and_deposits_retrievable_ticket(client):
    identify(client)
    service = create(
        client,
        "T2080 扫地机器人报错 EB1L 清洁后仍有异响，我的邮箱 someone@example.com "
        "电话 13800138000，订单号 Anker12345678",
    )
    seed_human_reply(
        service["service_ref"],
        "请先清洁边刷与传感器，再长按复位键10秒，升级固件后异响即可消除。",
    )
    staff = staff_client()
    payload = run(staff, service["service_ref"])
    ref = service["service_ref"]
    assert payload["status"] == "deposited"
    assert payload["ticket_count"] == 1
    assert payload["tickets"][0]["ticket"]["product_pn"] == "T2080"
    assert payload["tickets"][0]["ticket"]["fault_code"] == "EB1L"
    assert payload["redaction_summary"]["email"] == 1
    assert payload["redaction_summary"]["phone"] == 1
    assert payload["redaction_summary"]["order_ref"] == 1
    document, chunk = ticket_doc(ref, 1)
    assert document.visibility == "public"
    assert document.product_numbers == ["T2080"]
    assert document.kind == "agent_ticket"
    for raw in ("someone@example.com", "13800138000", "Anker12345678"):
        assert raw not in chunk.content
    for marker in ("[已脱敏:email]", "[已脱敏:phone]", "[已脱敏:order_ref]"):
        assert marker in chunk.content
    assert "人工客服解决步骤" in chunk.content
    result = retrieval("扫地机器人清洁后异响怎么处理", product="T2080")
    assert result["found"] is True
    assert any(
        item["document_id"] == f"agent-ticket-{ref}-1" for item in result["sources"]
    )


def test_multiple_problems_deposit_as_separate_tickets(client, monkeypatch):
    """一次对话含多个独立问题：LLM 批量抽取按条拆分，各自独立落库可检索。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_model", "test-model")

    async def fake_extraction(_state, _runtime):
        return TicketExtractionBatch(
            tickets=[
                TicketExtractionItem(
                    product_name="eufy S1 Pro",
                    part_name="边刷",
                    fault_code="EB1L",
                    problem_type="error",
                    symptom_summary="清洁后仍有异响，报错 EB1L",
                    resolution_steps=["清洁边刷缠绕", "长按复位键10秒"],
                    resolution_outcome="resolved",
                    locale="zh-CN",
                ),
                TicketExtractionItem(
                    part_name=None,
                    problem_type="other",
                    symptom_summary="无法连接 Wi-Fi，指示灯闪烁",
                    resolution_steps=["重置 Wi-Fi 模块", "重新配网"],
                    resolution_outcome="workaround",
                    locale="zh-CN",
                ),
            ]
        )

    monkeypatch.setattr(td, "_model_extraction", fake_extraction)
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响，另外无法连接 Wi-Fi")
    seed_human_reply(
        service["service_ref"],
        "先清洁边刷，长按复位键10秒；Wi-Fi 问题请重置模块后重新配网。",
    )
    staff = staff_client()
    ref = service["service_ref"]
    payload = run(staff, ref, {"product_pn": "T2080"})
    assert payload["status"] == "deposited"
    assert payload["ticket_count"] == 2
    doc1, chunk1 = ticket_doc(ref, 1)
    doc2, chunk2 = ticket_doc(ref, 2)
    assert doc1.visibility == "public" and doc2.visibility == "public"
    assert doc1.product_numbers == ["T2080"] and doc2.product_numbers == ["T2080"]
    assert "EB1L" in chunk1.content and "EB1L" not in chunk2.content
    assert "Wi-Fi" in chunk2.content and "Wi-Fi" not in chunk1.content
    result1 = retrieval("清洁后异响 EB1L 边刷复位", product="T2080")
    result2 = retrieval("无法连接 Wi-Fi 重新配网", product="T2080")
    assert result1["found"] and any(
        item["document_id"] == f"agent-ticket-{ref}-1" for item in result1["sources"]
    )
    assert result2["found"] and any(
        item["document_id"] == f"agent-ticket-{ref}-2" for item in result2["sources"]
    )


def test_missing_required_fields_skip_ticket_without_blocking(client):
    """必填缺失的子工单跳过并返回字段级缺失清单；可带 supplements 重试补齐。"""
    identify(client)
    service = create(client, "扫地机器人报错 EB1L 清洁后仍有异响")  # 无 PN、无已确认产品
    seed_human_reply(service["service_ref"], "清洁边刷后长按复位键10秒即可。")
    staff = staff_client()
    ref = service["service_ref"]
    payload = run(staff, ref)
    assert payload["status"] == "skipped"
    assert payload["reason"] == "MISSING_PRODUCT_PN"
    assert payload["tickets"][0]["skip_reason"] == "MISSING_PRODUCT_PN"
    # 字段级缺失清单 + 填写提示：供前端直接渲染人工补充表单
    assert payload["missing_fields"] == ["product_pn"]
    assert payload["tickets"][0]["missing_fields"] == ["product_pn"]
    prompt = payload["tickets"][0]["missing_field_prompts"][0]
    assert prompt["key"] == "product_pn"
    assert prompt["label"] == "产品型号 PN"
    assert prompt["hint"]
    assert agent_ticket_count(ref) == 0
    # 全部子工单缺必填时快照仍落库，工作台可查询「缺什么、等人补」
    view = staff.get(deposit_path(ref))
    assert view.json()["status"] == "skipped"
    assert view.json()["skipped"][0]["missing_fields"] == ["product_pn"]
    # 调用方（其他节点或人工填写后）携带 PN 重试：补齐后沉淀成功
    payload = run(staff, ref, {"product_pn": "T2080"})
    assert payload["status"] == "deposited"
    assert payload["missing_fields"] == []
    document, _ = ticket_doc(ref, 1)
    assert document.visibility == "public"
    assert retrieval("清洁后异响", product="T2080")["found"] is True


def test_supplement_values_are_redacted_too(client):
    identify(client)
    service = create(client, "T2080 扫地机器人报错 EB1L 清洁后仍有异响")
    seed_human_reply(service["service_ref"], "清洁边刷后长按复位键10秒即可。")
    staff = staff_client()
    ref = service["service_ref"]
    payload = run(
        staff,
        ref,
        {
            "product_pn": "T2080",
            "symptom_summary": "清洁后仍有异响，联系我 someone@example.com",
            "resolution_steps": "清洁边刷；长按复位键10秒",
        },
    )
    assert payload["status"] == "deposited"
    _, chunk = ticket_doc(ref, 1)
    assert "someone@example.com" not in chunk.content
    assert "[已脱敏:email]" in chunk.content


def test_rerun_overwrites_stale_tickets(client):
    """重复调用按序幂等覆盖，不产生文档堆积；上次多出的陈旧文档被清理。"""
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响，报错 EB1L")
    seed_human_reply(service["service_ref"], "清洁边刷后长按复位键10秒重置。")
    staff = staff_client()
    ref = service["service_ref"]
    run(staff, ref)
    payload = run(staff, ref)
    assert payload["status"] == "deposited"
    assert agent_ticket_count(ref) == 1
    assert payload["persisted"]["removed_stale"] == []


def test_revoke_takes_tickets_offline_and_rerun_restores(client):
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响，报错 EB1L")
    seed_human_reply(service["service_ref"], "清洁边刷后长按复位键10秒重置。")
    staff = staff_client()
    ref = service["service_ref"]
    run(staff, ref)
    response = post(staff, deposit_path(ref, "revoke"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "revoked"
    assert payload["visibility"] == "candidate"
    document, _ = ticket_doc(ref, 1)
    assert document.visibility == "candidate"
    assert not retrieval("扫地机器人清洁后异响", product="T2080")["found"]
    # 已回滚状态再次回滚被拒绝
    response = post(staff, deposit_path(ref, "revoke"))
    assert response.status_code == 409
    # 重新 run 可再次沉淀上线
    payload = run(staff, ref)
    assert payload["status"] == "deposited"
    document, _ = ticket_doc(ref, 1)
    assert document.visibility == "public"
    assert retrieval("扫地机器人清洁后异响", product="T2080")["found"] is True


def test_deposit_requires_staff_and_replays_idempotent_commands(client):
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响，报错 EB1L")
    seed_human_reply(service["service_ref"], "清洁边刷后长按复位键10秒重置。")
    ref = service["service_ref"]
    # 买家账号（服务发起人）无权调用
    denied = post(client, deposit_path(ref, "run"), {"supplements": {}})
    assert denied.status_code == 403
    staff = staff_client()
    # 缺少 Idempotency-Key
    response = staff.post(deposit_path(ref, "run"), json={"supplements": {}})
    assert response.status_code == 400
    # 幂等重放：同一 Key 重复提交返回既有状态，不重复抽取
    key = str(uuid4())
    first = post(staff, deposit_path(ref, "run"), {"supplements": {}}, key)
    assert first.status_code == 200
    assert first.json()["status"] == "deposited"
    replay = post(staff, deposit_path(ref, "run"), {"supplements": {}}, key)
    assert replay.status_code == 200
    assert replay.json()["status"] == "deposited"
    assert agent_ticket_count(ref) == 1
    view = staff.get(deposit_path(ref))
    assert view.json()["status"] == "deposited"
    # 同一 Key 不能承载不同内容
    conflict = post(
        staff, deposit_path(ref, "run"), {"supplements": {"product_pn": "T2080"}}, key
    )
    assert conflict.status_code == 409


def seed_knowledge_gap(ref, product="T2080"):
    """模拟主图在知识检索失败点转人工时持久化的 knowledge_gap 信号。"""
    with SessionLocal.begin() as db:
        service = db.scalar(select(Service).where(Service.service_ref == ref))
        service.agent_state = {
            **service.agent_state,
            "knowledge_gap": {
                "task_id": "task-fixture",
                "product": product,
                "status": "no_answer",
                "at": "2026-10-16T00:00:00+00:00",
            },
        }


def satisfaction(client, service, score=5):
    response = post(
        client,
        f"/api/services/{service['service_ref']}/satisfaction",
        {"expected_version": service["version"], "score": score, "nps_score": "promoter"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_satisfaction_after_knowledge_gap_auto_deposits(client):
    """检索失败→转人工→人工解决→评分结束：自动沉淀且下次可检索。"""
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响")
    ref = service["service_ref"]
    seed_knowledge_gap(ref)
    seed_human_reply(ref, "请先清洁边刷与传感器，再长按复位键10秒，异响即可消除。")
    satisfaction(client, service)
    document, chunk = ticket_doc(ref, 1)
    assert document.visibility == "public"
    assert "长按复位键10秒" in chunk.content
    assert agent_ticket_count(ref) == 1
    assert retrieval("清洁后异响", product="T2080")["found"] is True


def test_satisfaction_without_knowledge_gap_skips_auto_deposit(client):
    """检索未失败（无信号）的服务结束：不触发自动沉淀。"""
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响")
    seed_human_reply(service["service_ref"], "请先清洁边刷与传感器，再长按复位键10秒。")
    satisfaction(client, service)
    assert agent_ticket_count(service["service_ref"]) == 0


def test_close_action_after_knowledge_gap_auto_deposits(client):
    """买家主动 close 结束服务：检索失败信号存在时同样自动沉淀。"""
    from app.db import Job

    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响")
    ref = service["service_ref"]
    seed_knowledge_gap(ref)
    seed_human_reply(ref, "请先清洁边刷与传感器，再长按复位键10秒。")
    # 测试环境 worker 禁用，create 残留的 pending Job 会让 close 拒绝：清掉
    with SessionLocal.begin() as db:
        row = db.scalar(select(Service).where(Service.service_ref == ref))
        for job in db.scalars(
            select(Job).where(Job.session_id == row.id, Job.state.in_(["pending", "running"]))
        ):
            job.state = "superseded"
    response = post(
        client,
        f"/api/services/{ref}/actions",
        {"action": "close", "expected_version": service["version"]},
    )
    assert response.status_code == 200, response.text
    document, _ = ticket_doc(ref, 1)
    assert document.visibility == "public"
    assert agent_ticket_count(ref) == 1


def test_auto_deposit_without_human_answer_skipped(client):
    """检索失败但人工从未回复：结束后自动沉淀跳过（NO_HUMAN_ANSWER），不落库。"""
    identify(client)
    service = create(client, "T2080 扫地机器人清洁后仍有异响")
    ref = service["service_ref"]
    seed_knowledge_gap(ref)
    satisfaction(client, service)
    assert agent_ticket_count(ref) == 0
    # screen 早退不落快照：与手动 run 的 NO_HUMAN_ANSWER 行为一致
    staff = staff_client()
    view = staff.get(deposit_path(ref)).json()
    assert view["status"] == "none"
