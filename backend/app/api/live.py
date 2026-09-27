import asyncio
import hashlib
import io
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.auth import (
    COOKIE,
    DB,
    Auth,
    check_password,
    find_login,
    hash_password,
    identity,
    is_seller,
    issue_login,
    seller,
)
from app.config import get_settings
from app.contracts import (
    Action,
    Credentials,
    KnowledgeAction,
    KnowledgeInput,
    NewService,
    Proposal,
    Send,
)
from app.db import (
    Attachment,
    Document,
    Event,
    Knowledge,
    Login,
    Message,
    Service,
    SessionLocal,
    Task,
    User,
    now,
)
from app.knowledge import checks, document_dto, retrieve
from app.model import enqueue
from app.service import (
    check_version,
    command,
    detail_dto,
    event,
    get_service,
    message,
    owner_only,
    record_command,
    require_controller,
    summary_dto,
    takeover,
)

router = APIRouter()
attempts: dict[str, deque] = defaultdict(deque)


@router.get("/health")
def health(db: DB):
    db.execute(select(1))
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "storage": "postgresql",
        "capabilities": {
            "ai": bool(settings.llm_api_key and settings.llm_model),
            "vision": bool(settings.llm_api_key and settings.llm_model and settings.llm_vision),
            "orders": False,
            "video": False,
            "speech": False,
        },
    }


@router.get("/auth/me")
def me(request: Request, response: Response, db: DB):
    auth = find_login(request, db)
    if not auth:
        auth = issue_login(response, db)
        db.commit()
    response.headers["Cache-Control"] = "no-store"
    return identity(auth, db)


@router.post("/auth/{operation}")
def authenticate(
    operation: str, body: Credentials, request: Request, response: Response, db: DB, auth: Auth
):
    if operation not in {"login", "register"}:
        raise HTTPException(404)
    key = f"{request.client.host}:{body.email}"
    queue = attempts[key]
    while queue and queue[0] < monotonic() - 300:
        queue.popleft()
    if len(queue) >= 10:
        raise HTTPException(429, "尝试次数过多，请五分钟后重试")
    queue.append(monotonic())
    user = db.scalar(select(User).where(User.email == body.email))
    if operation == "register":
        if user:
            raise HTTPException(409, "邮箱已注册，请登录")
        user = User(
            email=body.email,
            name=body.name or body.email.split("@")[0],
            password=hash_password(body.password),
            role="buyer",
        )
        db.add(user)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "邮箱已注册，请登录") from exc
    elif not user or not check_password(body.password, user.password):
        raise HTTPException(401, "邮箱或密码不正确")
    guest = auth.owner if not auth.user_id else auth.claim_owner
    db.delete(auth)
    fresh = issue_login(response, db, user, guest if user.role == "buyer" else None)
    db.commit()
    return identity(fresh, db)


@router.post("/account/logout")
def logout(response: Response, db: DB, auth: Auth):
    db.delete(auth)
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/account/claim")
def claim(db: DB, auth: Auth):
    if not auth.user_id or not auth.claim_owner or is_seller(auth, db):
        raise HTTPException(409, "没有可绑定的访客服务")
    db.execute(update(Service).where(Service.owner == auth.claim_owner).values(owner=auth.owner))
    auth.claim_owner = None
    db.commit()
    return {"ok": True}


@router.get("/services")
def list_services(db: DB, auth: Auth):
    rows = db.scalars(
        select(Service)
        .where(Service.owner == auth.owner)
        .order_by(
            Service.updated_at.desc(),
        )
    )
    return [summary_dto(db, s) for s in rows]


@router.post("/services", status_code=201)
def create_service(body: NewService, request: Request, db: DB, auth: Auth):
    if is_seller(auth, db):
        raise HTTPException(403, "请使用买家账号发起服务")
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    if previous:
        return detail_dto(db, get_service(db, previous.service_ref, auth), auth)
    service = Service(owner=auth.owner, title=body.content[:60], summary={})
    db.add(service)
    db.flush()
    msg = message(db, service, "buyer", body.content)
    enqueue(db, service, msg)
    event(db, service, auth.owner, "created", "已保存问题")
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.get("/services/{ref}")
def read_service(ref: str, db: DB, auth: Auth):
    return detail_dto(db, get_service(db, ref, auth), auth)


@router.post("/services/{ref}/messages")
def send_message(ref: str, body: Send, request: Request, db: DB, auth: Auth):
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    staff = is_seller(auth, db)
    if staff:
        require_controller(service, auth)
    msg = message(db, service, "human" if staff else "buyer", body.content)
    service.status = "waiting_user" if staff else "in_progress"
    service.next_action = "查看工作人员回复并反馈" if staff else "等待处理，可继续补充材料"
    if not staff:
        if body.use_images and not get_settings().llm_vision:
            raise HTTPException(409, "当前未启用图片理解")
        enqueue(db, service, msg, body.use_images)
    event(db, service, auth.owner, "message", "工作人员已回复" if staff else "已补充信息")
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/actions")
def service_action(ref: str, body: Action, request: Request, db: DB, auth: Auth):
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    if body.action == "rate":
        owner_only(service, auth)
        if service.status != "closed" or body.rating is None:
            raise HTTPException(409, "服务结束后可评价")
        if service.version != body.expected_version:
            raise HTTPException(409, "服务已更新，请刷新")
        service.summary = {**service.summary, "rating": body.rating}
    else:
        check_version(service, body.expected_version)
    action = body.action
    descriptions = {
        "handoff": "已请求工作人员协助",
        "cancel_handoff": "已取消等待人工",
        "takeover": "工作人员已接手",
        "renew": "接管已续期",
        "release": "已交回服务队列",
        "transfer": "服务已转交",
        "note": body.text,
        "summary": "处理摘要已更新",
        "close": body.text or "买家确认问题已解决",
        "confirm": "买家已确认方案",
        "cancel_task": "方案已取消",
        "resolve_task": body.text,
        "rate": "已提交服务评价",
    }
    if action in {"takeover", "renew", "release", "transfer", "note", "summary", "resolve_task"}:
        seller(auth, db)
        if action != "takeover":
            require_controller(service, auth)
        if action in {"note", "resolve_task", "transfer"} and not body.text:
            raise HTTPException(422, "请填写处理说明")
        if action == "takeover":
            takeover(service, auth)
        elif action == "renew":
            service.lease_until = now() + timedelta(minutes=10)
        elif action in {"release", "transfer"}:
            target = db.get(User, body.target) if body.target else None
            if action == "transfer" and (not target or target.role != "seller"):
                raise HTTPException(422, "请选择有效的工作人员")
            service.assignee = target.id if target else None
            service.lease_until = now() + timedelta(minutes=10) if target else None
            service.controller_epoch += 1
            service.handoff = True
            service.status = "waiting_human"
            service.next_action = "等待工作人员处理，可继续补充信息"
        elif action == "summary":
            if not body.summary or any(len(v) > 4000 for v in body.summary.values()):
                raise HTTPException(422, "请填写有效摘要")
            service.summary = {**service.summary, **body.summary}
    elif action in {"handoff", "cancel_handoff", "close", "confirm", "cancel_task"}:
        owner_only(service, auth)
        if action == "handoff":
            service.handoff = True
            service.controller_epoch += 1
            service.status = "waiting_human"
            service.next_action = "等待工作人员接手；你的问题和材料已保留"
        elif action == "cancel_handoff":
            if service.assignee:
                raise HTTPException(409, "工作人员已接手，请在沟通记录中联系")
            service.handoff = False
            service.status = "open"
            service.next_action = "继续描述问题或查阅官方资料"
        elif action == "close":
            pending = db.scalar(
                select(Task.id)
                .where(
                    Task.session_id == service.id,
                    Task.status.not_in(["completed", "cancelled"]),
                )
                .limit(1)
            )
            if pending:
                raise HTTPException(409, "仍有未完成方案，请先完成或取消")
            service.status = "closed"
            service.controller_epoch += 1
            service.next_action = "服务已结束，记录可随时查阅"
    elif action not in {"rate"}:
        raise HTTPException(409, "已结束服务请发起新问题")
    if action in {"confirm", "cancel_task", "resolve_task"}:
        task = db.get(Task, body.task_id)
        if not task or task.session_id != service.id:
            raise HTTPException(404, "方案不存在")
        if action == "confirm":
            if task.status != "awaiting_confirmation":
                raise HTTPException(409, "方案状态已变化")
            task.status = "in_progress" if task.kind == "troubleshoot" else "waiting_external"
            service.status = "in_progress" if task.kind == "troubleshoot" else "waiting_external"
            service.next_action = (
                "按方案操作后反馈结果"
                if task.kind == "troubleshoot"
                else "申请已在本站记录；尚未提交至外部售后系统，等待工作人员办理"
            )
        elif action == "cancel_task":
            if task.status in {"completed", "cancelled"}:
                raise HTTPException(409, "该方案已结束")
            task.status = "cancelled"
        else:
            if task.kind != "troubleshoot":
                raise HTTPException(409, "外部业务尚未接入，不能确认维修、退换或质保办理完成")
            if task.status != "in_progress":
                raise HTTPException(409, "方案尚未开始或已经结束")
            task.status = "completed"
            task.resolution = body.text
        task.version += 1
    event(
        db,
        service,
        auth.owner,
        action,
        descriptions[action],
        private=action in {"note", "summary", "renew"},
    )
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/proposals")
def propose(ref: str, body: Proposal, request: Request, db: DB, auth: Auth):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    require_controller(service, auth)
    db.add(
        Task(
            session_id=service.id,
            kind=body.kind,
            title=body.title,
            detail=body.detail,
        )
    )
    service.status = "waiting_user"
    service.next_action = "查看并确认工作人员提出的处理方案"
    event(db, service, auth.owner, "proposal", f"已提出方案：{body.title}")
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/attachments")
async def upload(
    ref: str, request: Request, db: DB, auth: Auth, file: Annotated[UploadFile, File()]
):
    data = await file.read(10 * 1024 * 1024 + 1)
    await file.close()
    if not data or len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "请选择不超过 10 MB 的附件")
    mime = ""
    try:
        if data.startswith(b"%PDF-"):
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or not reader.pages:
                raise ValueError()
            mime = "application/pdf"
        else:
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > 25_000_000:
                    raise ValueError()
                mime = Image.MIME.get(img.format, "")
                img.verify()
            if mime not in {"image/jpeg", "image/png", "image/webp"}:
                raise ValueError()
    except (
        ValueError,
        SyntaxError,
        OSError,
        PdfReadError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ) as exc:
        raise HTTPException(415, "支持有效的 JPG、PNG、WebP 图片或非加密 PDF") from exc
    sha = hashlib.sha256(data).hexdigest()
    key, fingerprint, previous = command(db, auth, request, {"sha": sha, "name": file.filename})
    service = get_service(db, ref, auth, lock=True)
    owner_only(service, auth)
    if previous:
        return detail_dto(db, service, auth)
    if service.status == "closed":
        raise HTTPException(409, "服务已结束")
    if (
        db.scalar(
            select(func.count())
            .select_from(Attachment)
            .where(Attachment.session_id == service.id)
        )
        >= 12
    ):
        raise HTTPException(409, "每项服务最多保存 12 个附件")
    item = Attachment(
        session_id=service.id,
        name=Path(file.filename or "附件").name[:180],
        mime=mime,
        size=len(data),
        sha256=sha,
    )
    db.add(item)
    db.flush()
    folder = Path(get_settings().upload_dir)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / item.id
    path.write_bytes(data)
    path.chmod(0o600)
    event(db, service, auth.owner, "attachment", f"已上传材料：{item.name}")
    record_command(db, key, fingerprint, service)
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return detail_dto(db, service, auth)


@router.get("/services/{ref}/attachments/{attachment_id}")
def download(ref: str, attachment_id: str, db: DB, auth: Auth):
    service = get_service(db, ref, auth)
    item = db.get(Attachment, attachment_id)
    if not item or item.session_id != service.id:
        raise HTTPException(404)
    path = Path(get_settings().upload_dir) / item.id
    if not path.is_file():
        raise HTTPException(404, "附件文件暂不可用")
    return FileResponse(
        path,
        media_type=item.mime,
        filename=item.name,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/services/{ref}/events")
async def stream(ref: str, request: Request, db: DB, auth: Auth):
    service_id = get_service(db, ref, auth).id
    token = auth.token
    try:
        cursor = max(0, int(request.headers.get("last-event-id", "0")))
    except ValueError as exc:
        raise HTTPException(400, "无效事件编号") from exc
    db.rollback()

    async def events():
        nonlocal cursor
        while not await request.is_disconnected():
            with SessionLocal() as stream_db:
                login = stream_db.get(Login, token)
                if not login or login.expires <= now():
                    yield "event: expired\ndata: {}\n\n"
                    return
                try:
                    get_service(stream_db, ref, login)
                except HTTPException:
                    return
                query = select(Event).where(Event.session_id == service_id, Event.id > cursor)
                if not is_seller(login, stream_db):
                    query = query.where(Event.private.is_(False))
                rows = stream_db.scalars(query.order_by(Event.id).limit(100)).all()
                for row in rows:
                    cursor = row.id
                    yield f"id: {cursor}\nevent: changed\ndata: {{}}\n\n"
            yield ": heartbeat\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/staff/services")
def queue(db: DB, auth: Auth):
    seller(auth, db)
    return [
        summary_dto(db, s)
        for s in db.scalars(
            select(Service).order_by(Service.updated_at.desc()).limit(300),
        )
    ]


@router.get("/staff/members")
def staff_members(db: DB, auth: Auth):
    seller(auth, db)
    return [
        {"id": u.id, "name": u.name}
        for u in db.scalars(
            select(User).where(User.role == "seller"),
        )
    ]


@router.get("/resources")
def resources(db: DB, q: str = Query(default="", max_length=500), kind: str = ""):
    query = select(Document).order_by(Document.title)
    if kind:
        query = query.where(Document.kind == kind)
    docs = db.scalars(query).all()
    if q:
        docs = [d for d in docs if q.casefold() in d.title.casefold()]
    return {
        "documents": [document_dto(db, d) for d in docs],
        "passages": retrieve(db, q) if q else [],
    }


@router.get("/integrations/{name}")
def integration(name: str, auth: Auth):
    raise HTTPException(
        503,
        {
            "code": "INTEGRATION_NOT_CONFIGURED",
            "message": {
                "orders": "订单与质保系统尚未接入，暂不能验证归属或查询订单",
                "video": "真人视频服务尚未接入",
            }.get(name, "此服务尚未接入"),
        },
    )


def knowledge_dto(k: Knowledge) -> dict:
    return {
        "id": k.id,
        "title": k.title,
        "answer": k.answer,
        "conditions": k.conditions,
        "source_ids": k.source_ids,
        "state": k.state,
        "version": k.version,
        "checks": k.checks,
        "history": k.history,
        "updated_at": k.updated_at,
    }


@router.get("/staff/knowledge")
def knowledge_list(db: DB, auth: Auth):
    seller(auth, db)
    return [
        knowledge_dto(k)
        for k in db.scalars(
            select(Knowledge).order_by(
                Knowledge.updated_at.desc(),
            )
        )
    ]


@router.post("/staff/knowledge", status_code=201)
def knowledge_create(body: KnowledgeInput, db: DB, auth: Auth):
    seller(auth, db)
    if any(not db.get(Document, key) for key in body.source_ids):
        raise HTTPException(422, "来源不存在")
    item = Knowledge(
        **body.model_dump(),
        history=[
            {"action": "create", "actor": auth.user_id, "at": now().isoformat()},
        ],
    )
    db.add(item)
    db.commit()
    return knowledge_dto(item)


@router.post("/staff/knowledge/{item_id}")
def knowledge_change(item_id: str, body: KnowledgeAction, db: DB, auth: Auth):
    seller(auth, db)
    item = db.scalar(select(Knowledge).where(Knowledge.id == item_id).with_for_update())
    if not item:
        raise HTTPException(404)
    if item.version != body.expected_version:
        raise HTTPException(409, "条目已更新")
    transitions = {
        "review": ("draft", "review"),
        "check": ("review", "checked"),
        "publish": ("checked", "published"),
        "rollback": ("published", "rolled_back"),
    }
    if body.action == "reject":
        if item.state in {"published", "rolled_back", "rejected"}:
            raise HTTPException(409, "当前状态不能驳回")
        item.state = "rejected"
    else:
        before, after = transitions[body.action]
        if item.state != before:
            raise HTTPException(409, "请按审核、检查、发布顺序处理")
        if body.action in {"check", "publish"}:
            item.checks = checks(db, item)
            if not item.checks["passed"]:
                # Keep actual failed check results for review.
                item.version += 1
                db.commit()
                raise HTTPException(409, "来源或隐私检查未通过，请查看检查结果并重新整理")
        item.state = after
    item.version += 1
    item.updated_at = now()
    item.history = [
        *item.history,
        {
            "action": body.action,
            "reason": body.reason,
            "actor": auth.user_id,
            "at": now().isoformat(),
            "version": item.version,
        },
    ]
    db.commit()
    return knowledge_dto(item)


@router.get("/staff/metrics")
def metrics(db: DB, auth: Auth):
    seller(auth, db)
    statuses = dict(db.execute(select(Service.status, func.count()).group_by(Service.status)).all())
    ratings = [s.summary["rating"] for s in db.scalars(select(Service)) if s.summary.get("rating")]
    return {
        "services": sum(statuses.values()),
        "by_status": statuses,
        "messages": db.scalar(select(func.count()).select_from(Message)),
        "knowledge_published": db.scalar(
            select(func.count()).select_from(Knowledge).where(Knowledge.state == "published"),
        ),
        "ratings_count": len(ratings),
        "rating_average": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "measured_at": now(),
        "scope": "当前数据库全部服务",
    }
