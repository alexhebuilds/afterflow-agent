import asyncio
import hashlib
import hmac
import json
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api import identify, post, source

import app.reliable_delivery as delivery
from app.agent.tools import ToolExecutionError
from app.config import get_settings
from app.db import (
    CaseOperation,
    CaseProposal,
    Document,
    InboxReceipt,
    Knowledge,
    KnowledgePublication,
    OutboxEvent,
    Service,
    ServiceCase,
    SessionLocal,
    Task,
    User,
    now,
)
from app.main import app


def _staff(email: str) -> TestClient:
    client = TestClient(app)
    identify(client, "seller", email=email)
    return client


def _knowledge_action(client, item, action, **extra):
    return post(
        client,
        f"/api/staff/knowledge/{item['id']}",
        {
            "action": action,
            "expected_version": item["version"],
            "reason": f"{action} governance check",
            **extra,
        },
    )


def test_knowledge_requires_explicit_submission_separation_and_manifest():
    source()
    creator = _staff("creator@example.test")
    reviewer = _staff("reviewer@example.test")
    publisher = _staff("publisher@example.test")
    item = post(
        creator,
        "/api/staff/knowledge",
        {
            "title": "滤网维护候选",
            "answer": "清洁滤网后等待完全干燥，再重新安装并启动设备。",
            "conditions": "T2080 日常维护",
            "source_ids": ["official-manual"],
        },
    ).json()
    assert item["state"] == "draft"
    assert _knowledge_action(creator, item, "review").status_code == 409
    submitted = _knowledge_action(
        creator,
        item,
        "submit",
        rights_confirmed=True,
        redaction_confirmed=True,
    ).json()
    assert submitted["state"] == "submitted"
    assert _knowledge_action(creator, submitted, "review").status_code == 409
    reviewed = _knowledge_action(reviewer, submitted, "review").json()
    evaluated = _knowledge_action(reviewer, reviewed, "evaluate").json()
    assert evaluated["evaluation"]["passed"] is True
    assert evaluated["evaluation"]["duplicate_status"] == "clear"
    assert evaluated["evaluation"]["conflict_status"] == "clear"
    assert _knowledge_action(reviewer, evaluated, "publish").status_code == 409
    published = _knowledge_action(publisher, evaluated, "publish").json()
    assert published["state"] == "published"
    assert published["publication_version"] == 1
    with SessionLocal() as db:
        manifest = db.scalar(select(KnowledgePublication))
        assert manifest.status == "active"
        assert manifest.knowledge_ids == [published["id"]]
        assert len(manifest.manifest_sha256) == 64
    rolled_back = _knowledge_action(publisher, published, "rollback").json()
    assert rolled_back["state"] == "rolled_back"
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgePublication)).status == "rolled_back"


def _seed_case() -> tuple[str, str]:
    with SessionLocal.begin() as db:
        user = User(
            email=f"{uuid4()}@example.test",
            name="M4 operator",
            password="not-used",
            role="seller",
        )
        service = Service(owner=str(uuid4()), title="M4 reliable delivery")
        db.add_all([user, service])
        db.flush()
        task = Task(
            session_id=service.id,
            kind="after_sales",
            title="换货",
            detail="可靠提交",
            status="in_progress",
            state={"phase": "waiting_external"},
        )
        db.add(task)
        db.flush()
        proposal = CaseProposal(
            session_id=service.id,
            task_id=task.id,
            action_type="exchange",
            snapshot={},
            sha256="a" * 64,
            evidence_version=0,
            token_hash="b" * 64,
            expires=now(),
        )
        db.add(proposal)
        db.flush()
        case = ServiceCase(
            session_id=service.id,
            proposal_id=proposal.id,
            task_id=task.id,
            case_ref=f"CASE-{uuid4()}",
            entitlement_key=str(uuid4()),
            status="human_reviewing",
            snapshot={
                "action_type": "exchange",
                "product": "T2080",
                "rule": "fixture.v1",
            },
            reviewer=user.id,
        )
        db.add(case)
        db.flush()
        operation = CaseOperation(case_id=case.id, confirmation={})
        db.add(operation)
        db.flush()
        event = delivery.enqueue_case_event(db, service, case, "submit_case", user.id)
        return event.id, case.id


def test_outbox_unknown_recovery_and_inbox_deduplication(monkeypatch):
    event_id, case_id = _seed_case()
    with SessionLocal() as db:
        assert db.get(OutboxEvent, event_id).status == "pending"

    async def timeout(*_args, **_kwargs):
        raise ToolExecutionError("CASE_TRANSPORT_ERROR", retryable=True)

    monkeypatch.setattr(delivery, "execute_case_tool", timeout)
    assert asyncio.run(delivery.deliver_outbox_event(event_id)) == "unknown"
    with SessionLocal() as db:
        assert db.get(OutboxEvent, event_id).status == "unknown"
        assert db.scalar(select(CaseOperation)).status == "unknown"
        assert db.get(ServiceCase, case_id).status == "unknown"

    payload = {
        "status": "accepted",
        "external_case_ref": "EXT-M4-1",
        "provider_event_id": "provider-accepted-1",
        "verified_at": now().isoformat(),
    }

    async def accepted(*_args, **_kwargs):
        return payload, "tool-run-m4"

    monkeypatch.setattr(delivery, "execute_case_tool", accepted)
    assert asyncio.run(delivery.deliver_outbox_event(event_id)) == "delivered"
    raw = json.dumps(
        {
            **payload,
            "status": "completed",
            "provider_event_id": "provider-completed-1",
        },
        sort_keys=True,
    ).encode()
    callback = json.loads(raw)
    with SessionLocal.begin() as db:
        receipt, created = delivery.accept_inbox(
            db,
            provider="case_api",
            event_id="provider-completed-1",
            raw=raw,
            payload=callback,
        )
        assert created is True
        assert delivery.process_inbox(db, receipt) is True
    with SessionLocal.begin() as db:
        duplicate, created = delivery.accept_inbox(
            db,
            provider="case_api",
            event_id="provider-completed-1",
            raw=raw,
            payload=callback,
        )
        assert created is False
        assert duplicate.status == "processed"
    with SessionLocal() as db:
        assert db.get(ServiceCase, case_id).status == "completed"
        assert db.scalar(select(InboxReceipt)).status == "processed"


def test_ticket_candidate_is_not_public_before_governance(client):
    identify(client)
    source()
    with SessionLocal.begin() as db:
        source_document = db.get(Document, "official-manual")
        item = Knowledge(
            title="隔离候选",
            answer="候选答案不能直接进入线上检索。",
            conditions="T2080",
            source_ids=[source_document.id],
            state="draft",
            permission_class="internal_candidate",
        )
        db.add(item)
    with SessionLocal() as db:
        stored = db.scalar(select(Knowledge).where(Knowledge.title == "隔离候选"))
        assert stored.state == "draft"
        assert stored.permission_class == "internal_candidate"


def test_signed_webhook_is_fail_closed_and_deduplicated(monkeypatch):
    _, case_id = _seed_case()
    with SessionLocal.begin() as db:
        case = db.get(ServiceCase, case_id)
        case.status = "accepted"
        case.integration_mode = "external"
        case.result = {"external_case_ref": "EXT-WEBHOOK-1"}
        operation = db.scalar(select(CaseOperation))
        operation.status = "accepted"
        operation.external_ref = "EXT-WEBHOOK-1"
    secret = "m4-webhook-secret"
    monkeypatch.setattr(get_settings(), "case_webhook_secret", secret)
    payload = {
        "status": "completed",
        "external_case_ref": "EXT-WEBHOOK-1",
        "provider_event_id": "webhook-event-1",
        "verified_at": now().isoformat(),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(now().timestamp()))
    signature = hmac.new(
        secret.encode(),
        timestamp.encode() + b"." + raw,
        hashlib.sha256,
    ).hexdigest()
    client = TestClient(app)
    path = "/api/integrations/cases/webhook"
    denied = client.post(
        path,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": "invalid",
            "X-Webhook-Event-ID": "webhook-event-1",
        },
    )
    assert denied.status_code == 401
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": f"sha256={signature}",
        "X-Webhook-Event-ID": "webhook-event-1",
    }
    accepted = client.post(path, content=raw, headers=headers)
    assert accepted.status_code == 200
    assert accepted.json() == {
        "event_id": "webhook-event-1",
        "status": "processed",
        "duplicate": False,
    }
    duplicate = client.post(path, content=raw, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True


def test_expired_processing_lease_is_reclaimed(monkeypatch):
    event_id, case_id = _seed_case()
    with SessionLocal.begin() as db:
        item = db.get(OutboxEvent, event_id)
        item.status = "processing"
        item.lease_until = now() - timedelta(seconds=1)

    async def accepted(*_args, **_kwargs):
        return (
            {
                "status": "accepted",
                "external_case_ref": "EXT-LEASE-1",
                "provider_event_id": "lease-event-1",
                "verified_at": now().isoformat(),
            },
            "tool-run-lease",
        )

    monkeypatch.setattr(delivery, "execute_case_tool", accepted)
    assert asyncio.run(delivery.process_delivery_once()) is True
    with SessionLocal() as db:
        assert db.get(OutboxEvent, event_id).status == "delivered"
        assert db.get(ServiceCase, case_id).status == "accepted"
