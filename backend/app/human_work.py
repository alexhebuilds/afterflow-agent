"""Persistent human handoff work, SLA transitions, and staff-only projections."""

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import (
    Attachment,
    Delegation,
    Event,
    Evidence,
    HandoffPackage,
    InternalDraft,
    Service,
    ServiceCase,
    StaffWorkItem,
    Task,
    now,
)

TERMINAL = {"completed", "rejected", "cancelled"}
ACTIVE_WORK = {"queued", "active"}
RESOLUTION_CODES = {
    "resolved_guidance",
    "resolved_business",
    "referred_external",
    "unable_to_resolve",
    "duplicate_request",
}


def current_work_item(db: Session, service: Service, *, lock: bool = False) -> StaffWorkItem | None:
    query = (
        select(StaffWorkItem)
        .where(StaffWorkItem.session_id == service.id)
        .order_by(StaffWorkItem.updated_at.desc(), StaffWorkItem.created_at.desc())
        .limit(1)
    )
    return db.scalar(query.with_for_update() if lock else query)


def package_dto(package: HandoffPackage | None) -> dict | None:
    if not package:
        return None
    return {
        "id": package.id,
        "version": package.version,
        "reason_code": package.reason_code,
        "reason": package.reason,
        "priority": package.priority,
        "facts": {
            "confirmed": package.facts_confirmed,
            "inferred": package.facts_inferred,
            "missing": package.facts_missing,
            "conflict": package.facts_conflicting,
        },
        "attachment_refs": package.attachment_refs,
        "completed_steps": package.completed_steps,
        "diagnostic_hypotheses": package.diagnostic_hypotheses,
        "pending_tasks": package.pending_tasks,
        "business_states": package.business_states,
        "failed_delegations": package.failed_delegations,
        "recommended_next_actions": package.recommended_next_actions,
        "evidence_version": package.evidence_version,
        "created_at": package.created_at.isoformat(),
    }


def work_item_dto(item: StaffWorkItem | None) -> dict | None:
    if not item:
        return None
    return {
        "id": item.id,
        "queue_id": item.queue_id,
        "owner_id": item.owner_id,
        "status": item.status,
        "priority": item.priority,
        "lease_until": item.lease_until,
        "first_response_due_at": item.first_response_due_at,
        "resolution_due_at": item.resolution_due_at,
        "first_responded_at": item.first_responded_at,
        "escalation_level": item.escalation_level,
        "handoff_package_id": item.handoff_package_id,
        "resolution_code": item.resolution_code,
        "resolution_summary": item.resolution_summary,
        "resolution_evidence_refs": item.resolution_evidence_refs,
        "version": item.version,
    }


def draft_dto(draft: InternalDraft) -> dict:
    return {
        "id": draft.id,
        "content": draft.content,
        "status": draft.status,
        "version": draft.version,
        "work_item_id": draft.work_item_id,
        "handoff_package_id": draft.handoff_package_id,
        "evidence_version": draft.evidence_version,
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
    }


def _task_options(task: Task, cases: list[ServiceCase]) -> list[dict]:
    missing = list(task.state.get("missing_fields") or [])
    task_cases = [item for item in cases if item.task_id == task.id]
    pending_cases = [item for item in task_cases if item.status not in TERMINAL]
    options = [
        {
            "action_id": f"request_material:{task.id}",
            "label": "向买家补充材料",
            "target_task_ids": [task.id],
            "preconditions": ["工作人员持有有效接管租约"],
            "missing_materials": missing,
            "allowed_role": "seller",
            "risk_level": "low",
            "next_steps": ["选择缺失材料", "向买家发送明确问题", "等待买家补充"],
            "disabled_reason": None if missing else "当前任务没有登记缺失材料",
        }
    ]
    resolve_disabled = None
    if missing:
        resolve_disabled = "仍缺少：" + "、".join(missing)
    elif pending_cases:
        resolve_disabled = "关联业务单尚未终结"
    options.append(
        {
            "action_id": f"resolve:{task.id}",
            "label": "结构化办结此任务",
            "target_task_ids": [task.id],
            "preconditions": ["填写结果码与摘要", "提供可核验的证据引用"],
            "missing_materials": missing,
            "allowed_role": "seller",
            "risk_level": "medium" if task.kind in {"complaint", "human_request"} else "high",
            "next_steps": ["复核当前事实与业务状态", "提交结构化办结命令"],
            "disabled_reason": resolve_disabled,
        }
    )
    if task_cases:
        options.append(
            {
                "action_id": f"review_case:{task.id}",
                "label": "核验关联业务单",
                "target_task_ids": [task.id],
                "preconditions": ["领取对应办理任务"],
                "missing_materials": missing,
                "allowed_role": "seller",
                "risk_level": "high",
                "next_steps": ["核对业务单状态", "取得回执或明确失败结果"],
                "disabled_reason": None if pending_cases else "关联业务单已终结",
            }
        )
    return options


def create_handoff_records(
    db: Session,
    service: Service,
    *,
    reason: str,
    reason_code: str,
    priority: int,
    evidence: dict,
    timestamp: datetime,
) -> tuple[HandoffPackage, StaffWorkItem]:
    tasks = list(
        db.scalars(
            select(Task)
            .where(Task.session_id == service.id)
            .order_by(Task.created_at, Task.id)
        )
    )
    pending_tasks = [task for task in tasks if task.status not in TERMINAL]
    cases = list(db.scalars(select(ServiceCase).where(ServiceCase.session_id == service.id)))
    version = (
        db.scalar(
            select(HandoffPackage.version)
            .where(HandoffPackage.session_id == service.id)
            .order_by(HandoffPackage.version.desc())
            .limit(1)
        )
        or 0
    ) + 1

    def fact_rows(status: str) -> list[dict]:
        return [
            {
                "field": item.field,
                "value": item.value,
                "source_refs": [source.get("id") for source in item.sources if source.get("id")],
            }
            for item in evidence.values()
            if item.status == status
        ]

    options = [
        option
        for task in pending_tasks
        for option in _task_options(task, cases)
    ]
    package = HandoffPackage(
        session_id=service.id,
        version=version,
        reason_code=reason_code,
        reason=reason,
        priority=priority,
        facts_confirmed=fact_rows("confirmed"),
        facts_inferred=fact_rows("inferred"),
        facts_missing=fact_rows("missing"),
        facts_conflicting=fact_rows("conflict"),
        attachment_refs=list(
            dict.fromkeys(
                source.get("id")
                for item in evidence.values()
                for source in item.sources
                if source.get("id")
            )
        )[:40],
        completed_steps=[
            result
            for task in tasks
            for result in (task.state.get("step_results") or [])
        ][:100],
        diagnostic_hypotheses=list(service.agent_state.get("diagnostic_hypotheses") or [])[:50],
        pending_tasks=[
            {
                "id": task.id,
                "request_item_id": task.state.get("request_item_id"),
                "kind": task.kind,
                "status": task.status,
                "missing_fields": task.state.get("missing_fields", []),
            }
            for task in pending_tasks
        ],
        business_states=[
            {"case_ref": item.case_ref, "status": item.status, "task_id": item.task_id}
            for item in cases
        ],
        failed_delegations=[
            {"id": item.id, "task_id": item.task_id, "role": item.role, "status": item.status}
            for item in db.scalars(
                select(Delegation).where(
                    Delegation.session_id == service.id,
                    Delegation.status.in_(["failed", "cancelled", "superseded"]),
                )
            )
        ][:50],
        recommended_next_actions=options,
        evidence_version=service.evidence_version,
        created_at=timestamp,
    )
    db.add(package)
    db.flush()
    settings = get_settings()
    item = current_work_item(db, service, lock=True)
    if item and item.status in ACTIVE_WORK:
        item.handoff_package_id = package.id
        item.priority = max(item.priority, priority)
        item.status = (
            "active"
            if item.owner_id and item.lease_until and item.lease_until > timestamp
            else "queued"
        )
        item.updated_at = timestamp
        item.version += 1
    else:
        item = StaffWorkItem(
            session_id=service.id,
            queue_id="support",
            status="queued",
            priority=priority,
            first_response_due_at=timestamp
            + timedelta(minutes=settings.handoff_first_response_minutes),
            resolution_due_at=timestamp
            + timedelta(minutes=settings.handoff_resolution_minutes),
            handoff_package_id=package.id,
            created_at=timestamp,
            updated_at=timestamp,
        )
        db.add(item)
        db.flush()
    return package, item


def validate_action(item: StaffWorkItem, package: HandoffPackage, action_id: str) -> dict:
    option = next(
        (
            candidate
            for candidate in package.recommended_next_actions
            if candidate.get("action_id") == action_id
        ),
        None,
    )
    if not option:
        raise HTTPException(404, "当前交接包没有此可执行选项")
    if option.get("disabled_reason"):
        raise HTTPException(409, option["disabled_reason"])
    if item.status != "active":
        raise HTTPException(409, "请先领取人工工作项")
    return option


def valid_resolution_evidence(db: Session, service: Service, refs: list[str]) -> bool:
    if not refs:
        return False
    attachment_ids = set(
        db.scalars(select(Attachment.id).where(Attachment.session_id == service.id))
    )
    evidence_refs = {
        source.get("id")
        for item in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
        for source in item.sources
        if source.get("id")
    }
    return set(refs).issubset(attachment_ids | evidence_refs)


def scan_human_work_sla(db: Session, timestamp: datetime | None = None) -> int:
    timestamp = timestamp or now()
    changed = 0
    items = list(
        db.scalars(
            select(StaffWorkItem)
            .where(StaffWorkItem.status.in_(ACTIVE_WORK))
            .with_for_update(skip_locked=True)
        )
    )
    for item in items:
        item_changed = False
        service = db.get(Service, item.session_id)
        if not service:
            continue
        if item.status == "active" and item.lease_until and item.lease_until <= timestamp:
            item.status = "queued"
            item.owner_id = None
            item.lease_until = None
            service.assignee = None
            service.lease_until = None
            service.handoff = True
            service.handoff_status = "queued"
            service.status = "waiting_human"
            service.next_action = "工作人员接管已到期，服务仍在人工队列等待"
            _sla_event(db, service, item, "handoff_lease_expired", "人工租约到期，已回到队列")
            changed += 1
            item_changed = True
        if (
            item.first_responded_at is None
            and item.first_response_due_at <= timestamp
            and item.escalation_level < 1
        ):
            item.escalation_level = 1
            item.priority = max(item.priority, 80)
            item.queue_id = "support-escalated"
            item.status = "queued"
            item.owner_id = None
            item.lease_until = None
            service.assignee = None
            service.lease_until = None
            service.handoff_status = "queued"
            service.status = "waiting_human"
            service.next_action = "人工首响已超时，已升级服务队列"
            _sla_event(
                db,
                service,
                item,
                "handoff_first_response_overdue",
                "人工首响超时，已升级队列",
            )
            changed += 1
            item_changed = True
        if item.resolution_due_at <= timestamp and item.escalation_level < 2:
            item.escalation_level = 2
            item.priority = max(item.priority, 100)
            item.queue_id = "support-duty"
            item.status = "queued"
            item.owner_id = None
            item.lease_until = None
            service.assignee = None
            service.lease_until = None
            service.handoff_status = "queued"
            service.status = "waiting_human"
            service.next_action = "人工解决时限已超时，已升级值班队列"
            _sla_event(
                db,
                service,
                item,
                "handoff_resolution_overdue",
                "人工解决超时，已升级值班队列",
            )
            changed += 1
            item_changed = True
        if item_changed:
            item.updated_at = timestamp
    return changed


def _sla_event(
    db: Session,
    service: Service,
    item: StaffWorkItem,
    kind: str,
    detail: str,
) -> None:
    item.version += 1
    service.version += 1
    service.updated_at = now()
    db.add(
        Event(
            session_id=service.id,
            actor="system",
            kind=kind,
            detail=detail,
            private=True,
            payload={
                "work_item_id": item.id,
                "work_item_version": item.version,
                "queue_id": item.queue_id,
                "escalation_level": item.escalation_level,
            },
        )
    )
