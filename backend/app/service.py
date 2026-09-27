import hashlib
import json
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import is_seller
from app.db import Attachment, Command, Event, Login, Message, Service, Task, User, now


def get_service(db: Session, ref: str, auth: Login, lock: bool = False) -> Service:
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
) -> None:
    if service.status != "closed":
        tasks = db.scalars(select(Task).where(Task.session_id == service.id)).all()
        pending = [t for t in tasks if t.status not in {"completed", "cancelled"}]
        if any(t.status == "awaiting_confirmation" for t in pending):
            service.status = "waiting_user"
            service.next_action = "查看并确认工作人员提出的处理方案"
        elif any(t.status == "in_progress" for t in pending):
            service.status = "in_progress"
            service.next_action = "按方案操作，并在沟通记录中反馈结果"
        elif any(t.status == "waiting_external" for t in pending):
            service.status = "waiting_external"
            service.next_action = "本站申请已保存；外部尚未受理，等待工作人员办理"
        elif kind in {"cancel_task", "resolve_task"}:
            service.status = "waiting_user"
            service.next_action = "确认问题是否解决，或继续补充情况"
    service.version += 1
    service.updated_at = now()
    db.add(
        Event(
            session_id=service.id,
            actor=actor,
            kind=kind,
            detail=detail,
            private=private,
        )
    )


def message(db: Session, service: Service, role: str, content: str, citations=None) -> Message:
    msg = Message(session_id=service.id, role=role, content=content, citations=citations or [])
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


def summary_dto(db: Session, service: Service) -> dict:
    return {
        "service_ref": service.service_ref,
        "title": service.title,
        "product": service.product,
        "status": service.status,
        "next_action": service.next_action,
        "version": service.version,
        "created_at": service.created_at,
        "updated_at": service.updated_at,
        "handoff": service.handoff,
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
    attachments = db.scalars(select(Attachment).where(Attachment.session_id == service.id))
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
                "resolution": t.resolution,
                "version": t.version,
            }
            for t in tasks
        ],
        "attachments": [
            {
                "id": a.id,
                "name": a.name,
                "mime": a.mime,
                "size": a.size,
                "url": f"/api/services/{service.service_ref}/attachments/{a.id}",
                "created_at": a.created_at,
            }
            for a in attachments
        ],
        "events": [
            {"id": e.id, "kind": e.kind, "detail": e.detail, "created_at": e.created_at}
            for e in events
        ],
        "rating": service.summary.get("rating"),
        "can_reply": can_reply(service, auth) if staff else service.status != "closed",
    }
    if staff:
        assignee = db.get(User, service.assignee) if service.assignee else None
        result["staff"] = {
            "summary": {k: v for k, v in service.summary.items() if k != "rating"},
            "assignee": assignee.name if assignee else None,
            "assignee_id": service.assignee,
            "lease_until": service.lease_until,
            "lease_active": active_lease(service),
        }
    return result


def takeover(service: Service, auth: Login) -> None:
    if active_lease(service) and service.assignee != auth.user_id:
        raise HTTPException(409, "另一位工作人员正在处理此服务")
    service.assignee = auth.user_id
    service.lease_until = now() + timedelta(minutes=10)
    service.handoff = True
    service.controller_epoch += 1
    service.status = "in_progress"
    service.next_action = "工作人员正在处理，可以继续补充信息"
