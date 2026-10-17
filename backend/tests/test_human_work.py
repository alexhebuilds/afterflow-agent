from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth import hash_password
from app.db import (
    Document,
    Event,
    Evidence,
    Knowledge,
    Service,
    SessionLocal,
    StaffWorkItem,
    Task,
    User,
    now,
)
from app.human_work import scan_human_work_sla
from app.main import app


def post(client, path, body=None):
    return client.post(
        path,
        json=body,
        headers={"Idempotency-Key": str(uuid4())},
    )


def identify(client, role="buyer"):
    identity = client.get("/api/auth/me").json()
    client.headers["X-CSRF-Token"] = identity["csrf"]
    email = f"{uuid4()}@example.test"
    if role == "seller":
        with SessionLocal.begin() as db:
            db.add(
                User(
                    email=email,
                    name="M3 测试工作人员",
                    password=hash_password("test-pass-12345"),
                    role="seller",
                )
            )
        path = "/api/auth/login"
    else:
        path = "/api/auth/register"
    response = post(
        client,
        path,
        {
            "email": email,
            "name": "M3 测试账号",
            "password": "test-pass-12345",
        },
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return response.json()


def create(client):
    response = post(client, "/api/services", {"content": "需要工作人员继续处理"})
    assert response.status_code == 201, response.text
    return response.json()


def act(client, service, action, **values):
    return post(
        client,
        f"/api/services/{service['service_ref']}/actions",
        {"action": action, "expected_version": service["version"], **values},
    )


def test_internal_draft_is_private_and_requires_current_context(client):
    identify(client)
    service = create(client)
    service = act(client, service, "handoff").json()
    assert "staff" not in service or service["staff"] is None

    staff = TestClient(app)
    identify(staff, "seller")
    queue = staff.get("/api/staff/services").json()
    row = next(item for item in queue if item["service_ref"] == service["service_ref"])
    assert row["queue_status"] == "queued"
    assert row["owned_by_me"] is False

    service = act(staff, service, "takeover").json()
    item = service["staff"]["work_item"]
    saved = post(
        staff,
        f"/api/services/{service['service_ref']}/internal-drafts",
        {
            "expected_version": service["version"],
            "expected_work_item_version": item["version"],
            "content": "仅工作人员可见的 Copilot 草稿",
        },
    )
    assert saved.status_code == 201, saved.text
    service = saved.json()
    draft = service["staff"]["internal_drafts"][0]
    buyer_view = client.get(f"/api/services/{service['service_ref']}").text
    assert "Copilot 草稿" not in buyer_view

    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        stored.evidence_version += 1
    stale = post(
        staff,
        f"/api/services/{service['service_ref']}/internal-drafts/{draft['id']}/send",
        {
            "expected_version": service["version"],
            "expected_work_item_version": item["version"],
            "expected_draft_version": draft["version"],
        },
    )
    assert stale.status_code == 409


def test_sla_scan_requeues_and_escalates_without_returning_to_ai(client):
    identify(client)
    service = act(client, create(client), "handoff").json()
    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        item = db.scalar(select(StaffWorkItem).where(StaffWorkItem.session_id == stored.id))
        item.status = "active"
        item.owner_id = db.scalar(select(User.id).where(User.role == "buyer"))
        item.lease_until = now() - timedelta(minutes=1)
        item.first_response_due_at = now() - timedelta(minutes=2)
        item.resolution_due_at = now() - timedelta(minutes=1)
        stored.assignee = item.owner_id
        stored.lease_until = item.lease_until
        assert scan_human_work_sla(db) == 3

    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        item = db.scalar(select(StaffWorkItem).where(StaffWorkItem.session_id == stored.id))
        assert item.status == "queued"
        assert item.queue_id == "support-duty"
        assert item.escalation_level == 2
        assert item.owner_id is None
        assert stored.handoff is True
        assert stored.status == "waiting_human"
        kinds = set(db.scalars(select(Event.kind).where(Event.session_id == stored.id)))
        assert {
            "handoff_lease_expired",
            "handoff_first_response_overdue",
            "handoff_resolution_overdue",
        }.issubset(kinds)


def test_disabled_option_and_structured_resolution_are_server_enforced(client):
    identify(client)
    service = create(client)
    with SessionLocal.begin() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        task = Task(
            session_id=stored.id,
            kind="troubleshoot",
            title="核验故障",
            detail="核验完成后才能办结",
            status="in_progress",
            state={"missing_fields": ["fault_evidence"]},
        )
        db.add(task)
        db.add(
            Evidence(
                session_id=stored.id,
                field="staff_receipt",
                status="confirmed",
                value={"verified": True},
                sources=[{"id": "fixture-resolution-proof", "kind": "staff"}],
                confidence_bps=10000,
                confidence_method="staff_verified",
            )
        )
        stored.evidence_version += 1
    service = act(client, service, "handoff").json()

    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    task_id = service["staff"]["handoff_package"]["pending_tasks"][0]["id"]
    item = service["staff"]["work_item"]
    blocked = post(
        staff,
        f"/api/services/{service['service_ref']}/work-item-actions",
        {
            "expected_version": service["version"],
            "expected_work_item_version": item["version"],
            "action_id": f"resolve:{task_id}",
        },
    )
    assert blocked.status_code == 409
    incomplete = post(
        staff,
        f"/api/services/{service['service_ref']}/work-item-resolution",
        {
            "expected_version": service["version"],
            "expected_work_item_version": item["version"],
            "resolution_code": "resolved_guidance",
            "resolution_summary": "已核验设备恢复正常",
            "evidence_refs": ["fixture-resolution-proof"],
            "resolved_task_ids": [task_id],
        },
    )
    assert incomplete.status_code == 409

    with SessionLocal.begin() as db:
        task = db.get(Task, task_id)
        task.state = {**task.state, "missing_fields": []}
    resolved = post(
        staff,
        f"/api/services/{service['service_ref']}/work-item-resolution",
        {
            "expected_version": service["version"],
            "expected_work_item_version": item["version"],
            "resolution_code": "resolved_guidance",
            "resolution_summary": "已核验设备恢复正常",
            "evidence_refs": ["fixture-resolution-proof"],
            "resolved_task_ids": [task_id],
        },
    )
    assert resolved.status_code == 200, resolved.text
    result = resolved.json()
    assert result["handoff"] is False
    assert result["handoff_status"] == "completed"
    assert result["tasks"][0]["status"] == "completed"
    assert result["staff"]["work_item"]["resolution_code"] == "resolved_guidance"
    with SessionLocal() as db:
        suggestion = db.scalar(select(Knowledge))
        assert suggestion.state == "draft"
        assert suggestion.source_work_item_id == item["id"]
        assert suggestion.rights["status"] == "pending"
        assert db.get(Document, suggestion.source_ids[0]).visibility == "candidate"
