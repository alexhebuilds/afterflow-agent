"""Transactional outbox, signed inbox and deterministic provider-state reduction."""

import hashlib
import hmac
import json
from datetime import timedelta

from sqlalchemy import or_, select, text

from app.agent.audit import append_decision_event
from app.agent.tools import ToolExecutionError, execute_case_tool
from app.config import get_settings
from app.db import (
    CaseOperation,
    InboxReceipt,
    OutboxEvent,
    Service,
    ServiceCase,
    SessionLocal,
    Task,
    now,
)
from app.service import event

PROVIDER_STATES = {"accepted", "in_progress", "completed", "rejected"}
TERMINAL_PROVIDER_STATES = {"completed", "rejected"}
STATE_RANK = {
    "recorded": 0,
    "pending": 1,
    "unknown": 1,
    "accepted": 2,
    "in_progress": 3,
    "completed": 4,
    "rejected": 4,
}
AMBIGUOUS_ERRORS = {
    "CASE_TRANSPORT_ERROR",
    "TOOL_DEADLINE_EXCEEDED",
    "TOOL_CIRCUIT_OPEN",
}


def _is_ambiguous(code: str) -> bool:
    return code in AMBIGUOUS_ERRORS or code.startswith("CASE_HTTP_5")


def enqueue_case_event(db, service: Service, case: ServiceCase, tool_id: str, actor: str):
    operation = db.scalar(
        select(CaseOperation).where(CaseOperation.case_id == case.id).with_for_update()
    )
    if not operation:
        raise ValueError("case operation missing")
    suffix = case.version if tool_id == "sync_case" else case.snapshot["rule"]
    dedupe_key = hashlib.sha256(f"{case.entitlement_key}:{tool_id}:{suffix}".encode()).hexdigest()
    existing = db.scalar(select(OutboxEvent).where(OutboxEvent.dedupe_key == dedupe_key))
    if existing:
        if existing.status == "failed":
            existing.status = "pending"
            existing.next_attempt_at = now()
            existing.last_error = None
            existing.updated_at = now()
        return existing
    operation.idempotency_key = f"case:{dedupe_key}"
    operation.status = "pending"
    operation.version += 1
    operation.updated_at = now()
    item = OutboxEvent(
        session_id=service.id,
        case_id=case.id,
        operation_id=operation.id,
        event_type=tool_id,
        payload={"actor": actor},
        dedupe_key=dedupe_key,
    )
    db.add(item)
    db.flush()
    return item


def reduce_provider_result(db, case: ServiceCase, payload: dict, *, source: str) -> bool:
    status = payload.get("status")
    if status not in PROVIDER_STATES:
        raise ValueError("unsupported provider status")
    if status == "completed" and not (
        payload.get("provider_event_id") and payload.get("verified_at")
    ):
        raise ValueError("completed provider result is unverified")
    operation = db.scalar(
        select(CaseOperation).where(CaseOperation.case_id == case.id).with_for_update()
    )
    if not operation:
        raise ValueError("case operation missing")
    current = case.status
    if current in TERMINAL_PROVIDER_STATES:
        return current == status
    if STATE_RANK.get(status, -1) < STATE_RANK.get(current, -1):
        return False
    external_ref = payload.get("external_case_ref") or operation.external_ref
    if not external_ref:
        raise ValueError("external case reference missing")
    timestamp = now()
    case.integration_mode = "external"
    case.status = status
    case.result = {
        **case.result,
        "external_case_ref": external_ref,
        "provider_status": status,
        "provider_event_id": payload.get("provider_event_id"),
        "verified_at": payload.get("verified_at"),
        "provider_source": source,
        "at": timestamp.isoformat(),
    }
    case.version += 1
    operation.status = status
    operation.external_ref = external_ref
    operation.last_error = None
    operation.next_reconcile_at = None
    operation.confirmation = {
        **operation.confirmation,
        "external_case_ref": external_ref,
        "provider_event_id": payload.get("provider_event_id"),
        "verified_at": payload.get("verified_at"),
    }
    operation.version += 1
    operation.updated_at = timestamp
    task = db.get(Task, case.task_id)
    service = db.get(Service, case.session_id)
    if status == "completed":
        task.status = "completed"
        task.state = {**task.state, "phase": "completed"}
        task.resolution = "外部系统完成事件已核验"
        service.automation_outcome = "externally_verified"
    elif status == "rejected":
        task.status = "rejected"
        task.state = {**task.state, "phase": "rejected"}
        task.resolution = "外部系统已拒绝办理"
        service.automation_outcome = "externally_rejected"
    else:
        task.status = "in_progress"
        task.state = {**task.state, "phase": "waiting_external"}
        service.automation_outcome = "externally_accepted"
    task.version += 1
    event(
        db,
        service,
        "provider",
        "external_case_reduced",
        "外部办理状态已核验",
        payload={"case_id": case.id, "status": status, "source": source},
    )
    append_decision_event(
        db,
        service.id,
        "external_case_reduced",
        {"case_id": case.id, "status": status, "source": source},
        actor="provider",
    )
    return True


async def deliver_outbox_event(event_id: str) -> str:
    with SessionLocal.begin() as db:
        item = db.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update())
        if not item or item.status in {"delivered", "failed", "cancelled"}:
            return item.status if item else "missing"
        item.status = "processing"
        item.attempts += 1
        item.lease_until = now() + timedelta(seconds=30)
        item.updated_at = now()
        service_id = item.session_id
        case_id = item.case_id
        tool_id = item.event_type
        actor = item.payload["actor"]
    try:
        payload, tool_run_id = await execute_case_tool(
            service_id,
            case_id,
            tool_id,
            actor=actor,
        )
    except ToolExecutionError as exc:
        with SessionLocal.begin() as db:
            item = db.get(OutboxEvent, event_id)
            operation = db.get(CaseOperation, item.operation_id)
            ambiguous = _is_ambiguous(exc.code)
            item.status = "unknown" if ambiguous else "failed"
            item.last_error = exc.code
            item.lease_until = None
            item.next_attempt_at = now() + timedelta(seconds=min(300, 2**item.attempts))
            item.updated_at = now()
            operation.status = "unknown" if ambiguous else "failed"
            operation.last_error = exc.code
            operation.attempt_count += 1
            operation.next_reconcile_at = item.next_attempt_at if ambiguous else None
            operation.version += 1
            operation.updated_at = now()
            if ambiguous:
                case = db.get(ServiceCase, item.case_id)
                case.status = "unknown"
                case.version += 1
        return "unknown" if ambiguous else "failed"
    with SessionLocal.begin() as db:
        item = db.get(OutboxEvent, event_id)
        case = db.get(ServiceCase, item.case_id)
        reduce_provider_result(db, case, payload, source="outbox")
        item.status = "delivered"
        item.payload = {**item.payload, "tool_run_id": tool_run_id}
        item.last_error = None
        item.lease_until = None
        item.updated_at = now()
    return "delivered"


async def process_delivery_once() -> bool:
    with SessionLocal.begin() as db:
        item = db.scalar(
            select(OutboxEvent)
            .where(
                or_(
                    (
                        OutboxEvent.status.in_(["pending", "unknown"])
                        & (OutboxEvent.next_attempt_at <= now())
                    ),
                    ((OutboxEvent.status == "processing") & (OutboxEvent.lease_until < now())),
                ),
                OutboxEvent.attempts < get_settings().case_reconcile_max_attempts,
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .with_for_update(skip_locked=True)
        )
        if not item:
            return False
        if item.status == "unknown":
            case = db.get(ServiceCase, item.case_id)
            if case.result.get("external_case_ref"):
                item.event_type = "sync_case"
        event_id = item.id
    await deliver_outbox_event(event_id)
    return True


def valid_signature(secret: str, timestamp: str, raw: bytes, signature: str) -> bool:
    if not secret or not timestamp or not signature:
        return False
    expected = hmac.new(
        secret.encode(),
        timestamp.encode() + b"." + raw,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix("sha256="))


def accept_inbox(
    db,
    *,
    provider: str,
    event_id: str,
    raw: bytes,
    payload: dict,
) -> tuple[InboxReceipt, bool]:
    lock = int.from_bytes(
        hashlib.sha256(f"{provider}:{event_id}".encode()).digest()[:8],
        "big",
        signed=True,
    )
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    existing = db.scalar(
        select(InboxReceipt).where(
            InboxReceipt.provider == provider,
            InboxReceipt.event_id == event_id,
        )
    )
    body_sha256 = hashlib.sha256(raw).hexdigest()
    if existing:
        if existing.body_sha256 != body_sha256:
            raise ValueError("event id reused with different body")
        return existing, False
    receipt = InboxReceipt(
        provider=provider,
        event_id=event_id,
        body_sha256=body_sha256,
        payload=json.loads(json.dumps(payload)),
        signature_valid=True,
    )
    db.add(receipt)
    db.flush()
    return receipt, True


def process_inbox(db, receipt: InboxReceipt) -> bool:
    payload = receipt.payload
    external_ref = payload.get("external_case_ref")
    if not external_ref:
        raise ValueError("external case reference missing")
    operation = db.scalar(select(CaseOperation).where(CaseOperation.external_ref == external_ref))
    if not operation:
        receipt.status = "ignored"
        receipt.error = "CASE_NOT_FOUND"
        receipt.processed_at = now()
        return False
    case = db.get(ServiceCase, operation.case_id)
    applied = reduce_provider_result(db, case, payload, source="inbox")
    receipt.status = "processed" if applied else "ignored"
    receipt.processed_at = now()
    return applied
