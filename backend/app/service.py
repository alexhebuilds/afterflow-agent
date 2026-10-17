import hashlib
import json
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.agent.statuses import TASK_TERMINAL
from app.auth import is_seller
from app.db import (
    Attachment,
    Command,
    DecisionEvent,
    Event,
    GateDecision,
    HandoffPackage,
    InternalDraft,
    Job,
    Login,
    Message,
    RuleRun,
    RunAttempt,
    Service,
    ServiceCase,
    Task,
    ToolRun,
    User,
    now,
)
from app.human_work import current_work_item, draft_dto, package_dto, work_item_dto


def get_service(db: Session, ref: str, auth: Login, lock: bool = False) -> Service:
    if not auth.user_id:
        raise HTTPException(401, "请先登录或注册买家账号")
    query = select(Service).where(Service.service_ref == ref)
    service = db.scalar(query.with_for_update() if lock else query)
    if not service or (service.owner != auth.owner and not is_seller(auth, db)):
        raise HTTPException(404, "服务不存在或当前账号无权访问")
    return service


def owner_only(service: Service, auth: Login) -> None:
    if service.owner != auth.owner:
        raise HTTPException(403, "此操作仅限服务发起人")


def check_version(service: Service, expected: int) -> None:
    if service.version != expected:
        raise HTTPException(409, "服务已更新，请刷新后重试")
    if service.status == "closed":
        raise HTTPException(409, "服务已结束，记录只读；可发起新问题")


def active_lease(service: Service) -> bool:
    return bool(service.assignee and service.lease_until and service.lease_until > now())


def can_reply(service: Service, auth: Login) -> bool:
    return service.status != "closed" and active_lease(service) and service.assignee == auth.user_id


def require_controller(service: Service, auth: Login) -> None:
    if not can_reply(service, auth):
        raise HTTPException(409, "请先接管服务；接管已过期或由其他工作人员持有")


def event(
    db: Session,
    service: Service,
    actor: str,
    kind: str,
    detail: str = "",
    private: bool = False,
    payload: dict | None = None,
) -> None:
    if service.handoff and service.status != "closed":
        service.status = "in_progress" if active_lease(service) else "waiting_human"
    elif service.status != "closed":
        tasks = db.scalars(
            select(Task).where(
                Task.session_id == service.id,
                Task.origin == "staff",
            )
        ).all()
        pending = [task for task in tasks if task.status not in TASK_TERMINAL]
        if any(task.state.get("phase") == "awaiting_confirmation" for task in pending):
            service.status = "waiting_user"
            service.next_action = "查看并确认工作人员提出的处理方案"
        elif any(t.status == "in_progress" for t in pending):
            if any(t.state.get("phase") == "waiting_external" for t in pending):
                service.status = "waiting_external"
                service.next_action = "本站申请已保存；外部尚未受理，等待工作人员办理"
            else:
                service.status = "in_progress"
                service.next_action = "按方案操作，并在沟通记录中反馈结果"
        elif kind in {"cancel_task", "resolve_task"}:
            service.status = "waiting_user"
            service.next_action = "确认问题是否解决，或继续补充情况"
    service.version += 1
    service.updated_at = now()
    service.conversation_status = {
        "in_progress": "open",
        "open": "open",
    }.get(service.status, service.status)
    db.add(
        Event(
            session_id=service.id,
            actor=actor,
            kind=kind,
            detail=detail,
            private=private,
            payload={
                "state_version": service.version,
                "description": detail,
                **(payload or {}),
            },
        )
    )


def message(
    db: Session,
    service: Service,
    role: str,
    content: str,
    citations=None,
    attachment_refs=None,
    input_context=None,
) -> Message:
    msg = Message(
        session_id=service.id,
        role=role,
        content=content,
        citations=citations or [],
        attachment_refs=attachment_refs or [],
        input_context=input_context or {},
    )
    db.add(msg)
    db.flush()
    return msg


def command(
    db: Session,
    auth: Login,
    request: Request,
    body: dict,
) -> tuple[str, str, Command | None]:
    raw = request.headers.get("idempotency-key", "")
    if not 8 <= len(raw) <= 100:
        raise HTTPException(400, "缺少有效的 Idempotency-Key")
    key = f"{auth.owner}:{raw}"
    fingerprint = hashlib.sha256(
        json.dumps([request.url.path, body], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    previous = db.get(Command, key)
    if previous and previous.fingerprint != fingerprint:
        raise HTTPException(409, "同一操作编号不能用于不同内容")
    return key, fingerprint, previous


def record_command(db: Session, key: str, fingerprint: str, service: Service) -> None:
    db.add(Command(key=key, fingerprint=fingerprint, service_ref=service.service_ref))


def latest_public_replies(db: Session, services: list[Service]) -> dict[str, str]:
    session_ids = [service.id for service in services]
    if not session_ids:
        return {}
    position = func.row_number().over(
        partition_by=Message.session_id,
        order_by=(Message.created_at.desc(), Message.id.desc()),
    ).label("position")
    ranked = (
        select(
            Message.session_id.label("session_id"),
            Message.content.label("content"),
            position,
        )
        .where(
            Message.session_id.in_(session_ids),
            Message.role.in_(("ai", "human", "system")),
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked.c.session_id, ranked.c.content).where(ranked.c.position == 1)
    )
    return {row.session_id: row.content for row in rows}


def summary_dto(
    db: Session,
    service: Service,
    latest_reply: str | None = None,
) -> dict:
    return {
        "service_ref": service.service_ref,
        "title": service.title,
        "product": service.product,
        "status": service.status,
        "next_action": service.next_action,
        "latest_reply": latest_reply,
        "version": service.version,
        "created_at": service.created_at,
        "updated_at": service.updated_at,
        "handoff": service.handoff,
        "automation_outcome": service.automation_outcome,
        "handoff_status": service.handoff_status,
        "conversation_status": service.conversation_status,
    }


def emotion_dto(service: Service) -> dict:
    state = service.agent_state.get("emotion") or {}
    assessment = state.get("assessment") or {}
    strategy = state.get("strategy") or {}
    return {
        "level": assessment.get("level", "neutral"),
        "labels": assessment.get("labels", []),
        "urgency": assessment.get("urgency", "normal"),
        "transition": state.get("transition", "initial"),
        "strategy": strategy.get("code", "standard"),
        "queue_priority": strategy.get("queue_priority", 20),
        "turn": state.get("turn", 0),
        "effective_turn": state.get("effective_turn", 0),
        "adjustment_lag_turns": state.get("adjustment_lag_turns", 0),
    }


def staff_summary_dto(
    db: Session,
    service: Service,
    auth: Login,
    latest_reply: str | None = None,
) -> dict:
    item = current_work_item(db, service)
    lease_active = (
        bool(item.lease_until and item.lease_until > now())
        if item
        else active_lease(service)
    )
    owned_by_me = (
        bool(
            lease_active
            and item.owner_id == auth.user_id
            and item.status == "active"
        )
        if item
        else bool(lease_active and service.assignee == auth.user_id)
    )
    if item and item.status == "active":
        if owned_by_me:
            queue_status = "owned_by_me"
        elif lease_active:
            queue_status = "owned_by_other"
        else:
            queue_status = "waiting"
    elif item:
        queue_status = item.status
    elif owned_by_me:
        queue_status = "owned_by_me"
    elif lease_active:
        queue_status = "owned_by_other"
    elif service.status != "closed" and service.handoff_status in {
        "requested",
        "queued",
        "accepted",
    }:
        queue_status = "waiting"
    else:
        queue_status = "inactive"
    legacy_sla = service.agent_state.get("handoff_sla") or {}
    return {
        **summary_dto(db, service, latest_reply=latest_reply),
        "emotion": emotion_dto(service),
        "purchase_review": service.agent_state.get("purchase_review"),
        "queue_status": queue_status,
        "owned_by_me": owned_by_me,
        "lease_active": lease_active,
        "queue_priority": (
            item.priority if item else emotion_dto(service)["queue_priority"]
        ),
        "escalation_level": (
            item.escalation_level if item else legacy_sla.get("escalation_level", 0)
        ),
        "first_response_due_at": (
            item.first_response_due_at
            if item
            else legacy_sla.get("first_response_due_at")
        ),
        "resolution_due_at": (
            item.resolution_due_at
            if item
            else legacy_sla.get("resolution_due_at")
        ),
    }


def detail_dto(db: Session, service: Service, auth: Login) -> dict:
    staff = is_seller(auth, db)
    tasks = db.scalars(select(Task).where(Task.session_id == service.id).order_by(Task.created_at))
    messages = db.scalars(
        select(Message)
        .where(Message.session_id == service.id)
        .order_by(
            Message.created_at,
            Message.id,
        )
    )
    attachments = db.scalars(
        select(Attachment)
        .where(Attachment.session_id == service.id)
        .order_by(Attachment.created_at, Attachment.id)
    )
    query = select(Event).where(Event.session_id == service.id)
    if not staff:
        query = query.where(Event.private.is_(False))
    events = db.scalars(query.order_by(Event.id.desc()).limit(100))
    result = {
        **summary_dto(db, service),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "citations": m.citations,
                "attachment_refs": m.attachment_refs,
                "created_at": m.created_at,
            }
            for m in messages
        ],
        "tasks": [
            {
                "id": t.id,
                "kind": t.kind,
                "title": t.title,
                "detail": t.detail,
                "status": t.status,
                "phase": t.state.get("phase"),
                "resolution": (
                    t.resolution
                    if staff or not t.resolution.isupper()
                    else "已保存核验结果，可联系工作人员复核"
                ),
                "version": t.version,
                "origin": t.origin,
            }
            for t in tasks
        ],
        "attachments": [
            {
                "id": a.id,
                "name": a.name,
                "mime": a.mime,
                "size": a.size,
                "url": f"/api/v1/services/{service.service_ref}/attachments/{a.id}",
                "created_at": a.created_at,
            }
            for a in attachments
        ],
        "events": [
            {
                "id": e.id,
                "kind": e.kind,
                "detail": (
                    e.detail
                    if staff or e.kind != "public_stage_changed"
                    else PUBLIC_STAGE_LABELS.get(e.detail, "正在处理")
                ),
                "created_at": e.created_at,
            }
            for e in events
        ],
        "rating": service.summary.get("rating"),
        "can_reply": can_reply(service, auth) if staff else service.status != "closed",
    }
    job = db.scalar(select(Job).where(Job.session_id == service.id).order_by(Job.created_at.desc()))
    result["run"] = (
        {
            "run_id": job.id,
            "run_version": job.run_version,
            "run_status": job.state,
            "run_attempt_id": job.current_attempt_id if staff else None,
            "public_stage": job.public_stage,
        }
        if job
        else None
    )
    result["action_card"] = (
        service.agent_state.get("action_card")
        if not service.handoff and service.status != "closed"
        else None
    )
    response = service.agent_state.get("response") or {}
    result["emotion_tone"] = response.get("emotion_tone", "neutral") if staff else "neutral"
    emotion_strategy = (service.agent_state.get("emotion") or {}).get("strategy") or {}
    result["digital_human_state"] = (
        "comforting"
        if emotion_strategy.get("code")
        in {"comfort_first", "rapid_resolution", "escalation_alert"}
        else "idle"
    )
    care_card = service.agent_state.get("care_card")
    if not staff and care_card and isinstance(care_card, dict):
        # 关怀卡为会话启动时的业务记录快照；仅暴露买家侧投影，不含内部判断。
        result["care_card"] = {
            "open_tasks": care_card.get("open_tasks", []),
            "recent_resolutions": care_card.get("recent_resolutions", []),
            "follow_ups": care_card.get("follow_ups", []),
        }
    if result["action_card"]:
        result["action_card"] = {k: v for k, v in result["action_card"].items() if k != "token"}
    cases = list(db.scalars(select(ServiceCase).where(ServiceCase.session_id == service.id)))
    result["cases"] = [
        {
            "id": c.id,
            "case_ref": c.case_ref,
            "status": c.status,
            "version": c.version,
            "integration_mode": c.integration_mode,
            "action_type": c.snapshot["action_type"],
            "summary": c.snapshot["summary"],
            "latest_note": c.result.get("note"),
            "reviewer_owned": bool(staff and c.reviewer == auth.user_id),
        }
        for c in cases
    ]
    result["case_status"] = cases[-1].status if cases else "none"
    result["approval_status"] = "not_required"
    if staff:
        from app.agent.domain import facts

        work_item = current_work_item(db, service)
        package = (
            db.get(HandoffPackage, work_item.handoff_package_id)
            if work_item
            else None
        )
        assignee = db.get(User, work_item.owner_id) if work_item and work_item.owner_id else None
        drafts = (
            list(
                db.scalars(
                    select(InternalDraft)
                    .where(
                        InternalDraft.session_id == service.id,
                        InternalDraft.status == "draft",
                    )
                    .order_by(InternalDraft.updated_at.desc())
                )
            )
            if work_item
            else []
        )
        result["staff"] = {
            "summary": {k: v for k, v in service.summary.items() if k != "rating"},
            "emotion": emotion_dto(service),
            "purchase_review": service.agent_state.get("purchase_review"),
            "service_context": service.agent_state.get("service_context", {}),
            "handoff_package": package_dto(package)
            or service.agent_state.get("active_handoff_package"),
            "handoff_sla": (
                {
                    "first_response_due_at": work_item.first_response_due_at,
                    "resolution_due_at": work_item.resolution_due_at,
                    "first_responded_at": work_item.first_responded_at,
                    "escalation_level": work_item.escalation_level,
                }
                if work_item
                else service.agent_state.get("handoff_sla")
            ),
            "work_item": work_item_dto(work_item),
            "internal_drafts": [draft_dto(item) for item in drafts],
            "assignee": assignee.name if assignee else None,
            "assignee_id": work_item.owner_id if work_item else service.assignee,
            "lease_until": work_item.lease_until if work_item else service.lease_until,
            "lease_active": bool(
                work_item
                and work_item.owner_id
                and work_item.lease_until
                and work_item.lease_until > now()
            )
            if work_item
            else active_lease(service),
            "evidence": [
                {
                    "field": e.field,
                    "status": e.status,
                    "version": e.version,
                    "confidence_bps": e.confidence_bps,
                    "confidence_method": e.confidence_method,
                    "source_refs": [s["id"] for s in e.sources],
                }
                for e in facts(db, service).values()
            ],
            "agent_tasks": [
                {"id": t.id, "state": {k: v for k, v in t.state.items() if k != "knowledge"}}
                for t in db.scalars(
                    select(Task).where(Task.session_id == service.id, Task.origin == "agent")
                )
            ],
            "run_attempts": [
                {"id": a.id, "version": a.version, "status": a.status, "counters": a.counters}
                for a in db.scalars(select(RunAttempt).where(RunAttempt.run_id == job.id))
            ]
            if job
            else [],
            "gate_decisions": [
                {
                    "id": gate.id,
                    "risk": gate.risk,
                    "score_bps": gate.score_bps,
                    "threshold_bps": gate.threshold_bps,
                    "decision": gate.decision,
                    "reason_codes": gate.reason_codes,
                    "created_at": gate.created_at,
                }
                for gate in db.scalars(
                    select(GateDecision)
                    .where(GateDecision.session_id == service.id)
                    .order_by(GateDecision.created_at.desc())
                    .limit(10)
                )
            ],
            "tool_runs": [
                {
                    "id": run.id,
                    "tool_id": run.tool_id,
                    "status": run.status,
                    "error_code": run.error_code,
                    "attempts": run.attempts,
                    "duration_ms": run.duration_ms,
                }
                for run in db.scalars(
                    select(ToolRun)
                    .where(ToolRun.session_id == service.id)
                    .order_by(ToolRun.started_at.desc())
                    .limit(10)
                )
            ],
            "rule_runs": [
                {
                    "id": run.id,
                    "policy_version": run.policy_version,
                    "status": run.output["status"],
                    "reason_codes": run.output["reason_codes"],
                    "created_at": run.created_at,
                }
                for run in db.scalars(
                    select(RuleRun)
                    .where(RuleRun.session_id == service.id)
                    .order_by(RuleRun.created_at.desc())
                    .limit(10)
                )
            ],
            "audit": {
                "events": db.scalar(
                    select(func.count())
                    .select_from(DecisionEvent)
                    .where(DecisionEvent.session_id == service.id)
                )
                or 0,
                "head": db.scalar(
                    select(DecisionEvent.event_hash)
                    .where(DecisionEvent.session_id == service.id)
                    .order_by(DecisionEvent.id.desc())
                    .limit(1)
                ),
            },
        }
    return result


PUBLIC_STAGE_LABELS = {
    "accepted": "已接收",
    "understanding": "正在理解问题",
    "confirming_product": "正在确认产品",
    "searching_guidance": "正在查阅官方资料",
    "checking_order": "正在查询订单",
    "checking_policy": "正在核验服务条件",
    "preparing_next_step": "正在整理下一步",
    "waiting_user": "等待补充信息",
    "waiting_human": "等待工作人员",
    "finished": "本轮处理结束",
}


def takeover(db: Session, service: Service, auth: Login) -> None:
    item = current_work_item(db, service, lock=True)
    if not item or item.status not in {"queued", "active"}:
        raise HTTPException(409, "当前没有可领取的人工工作项")
    if item.lease_until and item.lease_until > now() and item.owner_id != auth.user_id:
        raise HTTPException(409, "另一位工作人员正在处理此服务")
    timestamp = now()
    item.owner_id = auth.user_id
    item.lease_until = timestamp + timedelta(minutes=10)
    item.status = "active"
    item.version += 1
    item.updated_at = timestamp
    if not item.first_responded_at:
        item.first_responded_at = timestamp
    service.assignee = auth.user_id
    service.lease_until = item.lease_until
    service.handoff = True
    service.handoff_status = "accepted"
    service.controller_epoch += 1
    service.status = "in_progress"
    service.next_action = "工作人员正在处理，可以继续补充信息"
    service.agent_state = {
        **service.agent_state,
        "handoff_sla": {
            "first_response_due_at": item.first_response_due_at.isoformat(),
            "resolution_due_at": item.resolution_due_at.isoformat(),
            "first_responded_at": item.first_responded_at.isoformat(),
            "escalation_level": item.escalation_level,
        },
    }
