import asyncio
import hashlib
import io
import json
import unicodedata
from collections import defaultdict, deque
from datetime import timedelta
from difflib import SequenceMatcher
from pathlib import Path
from time import monotonic
from typing import Annotated

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.agent.behavior_contract import PublicServiceStandards, public_service_standards
from app.agent.domain import (
    cancel_runs,
    closure_allowed,
    put_fact,
    request_handoff,
    task_phase,
)
from app.agent.task_graph import refresh_task_schedule
from app.agent.views import StaffServiceSummaryView
from app.asr import TranscriptionError, transcribe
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
    require_buyer,
    seller,
)
from app.care import (
    PREFERENCE_KEYS,
    active_preferences,
    build_care_card,
    revoke_preference,
    upsert_preference,
)
from app.catalog import (
    CatalogUnavailable,
    ProductImageUnavailable,
    controlled_product_context,
    find_product,
    product_dto,
    product_image,
    search_catalog_resources,
    search_products,
)
from app.competition import normalize_dealer_name
from app.config import get_settings
from app.contracts import (
    Action,
    ContentImageInput,
    ContentImageView,
    Credentials,
    InternalDraftInput,
    InternalDraftSend,
    KnowledgeAction,
    KnowledgeInput,
    NewService,
    PreferenceInput,
    Proposal,
    Send,
    SpeechRenderView,
    StagedAttachment,
    StartAnalysis,
    TranscriptionView,
    WorkItemAction,
    WorkItemResolution,
)
from app.db import (
    Attachment,
    AuthorizedDealer,
    CustomerPreference,
    Document,
    Event,
    GateDecision,
    HandoffPackage,
    InternalDraft,
    Job,
    Knowledge,
    Login,
    Message,
    SandboxOrder,
    SandboxOrderLine,
    Service,
    ServiceCase,
    SessionLocal,
    StaffWorkItem,
    Task,
    ToolRun,
    User,
    now,
)
from app.human_work import (
    current_work_item,
    valid_resolution_evidence,
    validate_action,
)
from app.image_generation import (
    ImageGenerationError,
    generate_content_image,
    generated_content,
)
from app.knowledge import checks, document_dto, retrieve
from app.knowledge_governance import (
    evaluate as evaluate_knowledge,
)
from app.knowledge_governance import (
    publish as publish_knowledge,
)
from app.knowledge_governance import (
    rollback as rollback_knowledge,
)
from app.knowledge_governance import (
    suggest_from_resolution,
)
from app.knowledge_release import build_and_activate_manifest
from app.media import (
    MediaPreparationError,
    validate_video_bytes,
    video_backend_available,
)
from app.model import enqueue
from app.product_identify import identify_products
from app.service import (
    check_version,
    command,
    detail_dto,
    event,
    get_service,
    latest_public_replies,
    message,
    owner_only,
    record_command,
    require_controller,
    staff_summary_dto,
    summary_dto,
    takeover,
)
from app.speech import SpeechError, cached_render, render_message
from app.staged_uploads import (
    StagedUpload,
    StagedUploadUnavailable,
    discard_staged_upload,
    resolve_staged_upload,
    stage_upload,
)

router = APIRouter()
attempts: dict[str, deque] = defaultdict(deque)
VISUAL_MIME_PREFIXES = ("image/", "video/")


def _attachments_for_message(
    db: DB,
    service: Service,
    attachment_refs: list[str],
) -> list[Attachment]:
    if not attachment_refs:
        return []
    items = list(
        db.scalars(
            select(Attachment).where(
                Attachment.session_id == service.id,
                Attachment.id.in_(attachment_refs),
            )
        )
    )
    by_id = {item.id: item for item in items}
    if len(by_id) != len(attachment_refs):
        raise HTTPException(422, "附件不存在、已失效或不属于当前服务")
    return [by_id[item_id] for item_id in attachment_refs]


def _legacy_visual_attachments(db: DB, service: Service) -> list[Attachment]:
    return list(
        db.scalars(
            select(Attachment)
            .where(
                Attachment.session_id == service.id,
                Attachment.mime.like("image/%") | Attachment.mime.like("video/%"),
            )
            .order_by(Attachment.created_at.desc(), Attachment.id.desc())
            .limit(2)
        )
    )


@router.get("/health")
def health(db: DB):
    db.execute(select(1))
    settings = get_settings()
    sandbox_orders = db.scalar(select(func.count()).select_from(SandboxOrder)) or 0
    external_orders = bool(
        settings.order_integration_mode == "external" and settings.order_api_base_url
    )
    return {
        "status": "ok",
        "service": settings.app_name,
        "storage": "postgresql",
        "capabilities": {
            "ai": bool(settings.llm_api_key and settings.llm_model),
            "vision": bool(settings.llm_api_key and settings.llm_model and settings.llm_vision),
            "orders": external_orders or bool(sandbox_orders),
            "orders_mode": (
                "external"
                if external_orders
                else "sandbox"
                if sandbox_orders and settings.order_integration_mode == "sandbox"
                else "unavailable"
            ),
            "cases": bool(settings.case_api_base_url)
            or settings.case_integration_mode == "sandbox",
            "cases_mode": (
                "external" if settings.case_api_base_url else settings.case_integration_mode
            ),
            "video": bool(
                settings.llm_api_key
                and settings.llm_model
                and settings.llm_vision
                and video_backend_available()
            ),
            "speech": settings.tts_configured,
            "speech_mode": "api" if settings.tts_configured else "browser_fallback",
            "digital_human": True,
            "digital_human_mode": "lightweight_speech",
            "asr": settings.asr_configured,
            "asr_mode": "api" if settings.asr_configured else "unavailable",
            "content_image_generation": settings.image_generation_configured,
            "content_image_classification": "non_evidence",
        },
    }


@router.get("/service-standards")
def service_standards() -> PublicServiceStandards:
    return public_service_standards()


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


def _preference_view(item: CustomerPreference) -> dict:
    return {
        "key": item.key,
        "value": item.value,
        "version": item.version,
        "consent_at": item.consent_at.isoformat(),
        "expires_at": item.expires_at.isoformat(),
        "revoked": item.revoked,
    }


@router.get("/preferences")
def read_preferences(db: DB, auth: Auth):
    if not auth.user_id:
        raise HTTPException(403, "登录买家后可启用偏好记忆")
    if is_seller(auth, db):
        raise HTTPException(403, "偏好记忆仅面向买家账号")
    active_preferences(db, auth.owner)
    db.commit()
    rows = db.scalars(
        select(CustomerPreference).where(
            CustomerPreference.owner == auth.owner,
            CustomerPreference.key.in_(PREFERENCE_KEYS),
            CustomerPreference.revoked.is_(False),
        )
    )
    return [_preference_view(item) for item in rows if item.expires_at > now()]


@router.put("/preferences")
def write_preference(body: PreferenceInput, db: DB, auth: Auth):
    if not auth.user_id:
        raise HTTPException(403, "登录买家后可启用偏好记忆")
    if is_seller(auth, db):
        raise HTTPException(403, "偏好记忆仅面向买家账号")
    if not body.consent:
        raise HTTPException(422, "保存偏好需要明确授权")
    item = upsert_preference(db, auth.owner, body.key, body.value, None)
    db.commit()
    return _preference_view(item)


@router.delete("/preferences/{key}")
def delete_preference(key: str, db: DB, auth: Auth):
    if not auth.user_id:
        raise HTTPException(403, "登录买家后可启用偏好记忆")
    if is_seller(auth, db):
        raise HTTPException(403, "偏好记忆仅面向买家账号")
    if key not in PREFERENCE_KEYS:
        raise HTTPException(404, "偏好项不存在")
    if not revoke_preference(db, auth.owner, key):
        raise HTTPException(404, "偏好项不存在或已撤回")
    db.commit()
    return {"ok": True}


@router.get("/services")
def list_services(db: DB, auth: Auth):
    require_buyer(auth, db)
    rows = list(
        db.scalars(
            select(Service)
            .where(Service.owner == auth.owner)
            .order_by(
                Service.updated_at.desc(),
            )
        )
    )
    replies = latest_public_replies(db, rows)
    return [summary_dto(db, service, replies.get(service.id)) for service in rows]


@router.post("/services", status_code=201)
def create_service(body: NewService, request: Request, db: DB, auth: Auth):
    require_buyer(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    if previous:
        return detail_dto(db, get_service(db, previous.service_ref, auth), auth)
    product_context = None
    if body.product_id:
        try:
            product_profile = find_product(body.product_id)
        except CatalogUnavailable as exc:
            raise HTTPException(503, "产品目录暂不可用") from exc
        if not product_profile:
            raise HTTPException(422, "product_id 不属于当前已发布产品目录")
        product_context = controlled_product_context(product_profile)
    product_name = "待识别产品"
    if product_context:
        product_name = product_context["product_name"]
        if product_context["pn"]:
            product_name = f"{product_name} · {product_context['pn']}"
    service = Service(
        owner=auth.owner,
        title=body.content[:60],
        product=product_name,
        summary={},
        agent_state={
            **({"product_context": product_context} if product_context else {}),
            "care_card": build_care_card(db, auth.owner),
        },
    )
    db.add(service)
    db.flush()
    msg = message(
        db,
        service,
        "buyer",
        body.content,
        input_context=(
            {"voice_acoustic": body.voice_context.model_dump(exclude_none=True)}
            if body.voice_context
            else None
        ),
    )
    if product_context and product_context["pn"]:
        put_fact(
            db,
            service,
            "product",
            product_context["pn"],
            product_context["evidence_ref"],
            kind="controlled_catalog",
        )
    if body.defer_analysis:
        service.next_action = "上传本轮材料后开始分析"
    else:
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
    attachments = _attachments_for_message(db, service, body.attachment_refs)
    if body.use_images and not attachments:
        attachments = _legacy_visual_attachments(db, service)
    attachment_refs = [item.id for item in attachments]
    visual_attachments = [
        item for item in attachments if item.mime.startswith(VISUAL_MIME_PREFIXES)
    ]
    if body.use_images and visual_attachments and not get_settings().llm_vision:
        raise HTTPException(409, "当前未启用图片或视频理解")
    msg = message(
        db,
        service,
        "human" if staff else "buyer",
        body.content,
        attachment_refs=attachment_refs,
        input_context=(
            {"voice_acoustic": body.voice_context.model_dump(exclude_none=True)}
            if body.voice_context and not staff
            else None
        ),
    )
    service.status = "waiting_user" if staff else "in_progress"
    service.next_action = "查看工作人员回复并反馈" if staff else "等待处理，可继续补充材料"
    if not staff:
        enqueue(db, service, msg, body.use_images and bool(visual_attachments))
    event(db, service, auth.owner, "message", "工作人员已回复" if staff else "已补充信息")
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/start-analysis")
def start_analysis(
    ref: str,
    body: StartAnalysis,
    request: Request,
    db: DB,
    auth: Auth,
):
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    owner_only(service, auth)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    if service.status == "closed":
        raise HTTPException(409, "服务已结束")
    msg = db.get(Message, body.message_id)
    if not msg or msg.session_id != service.id or msg.role != "buyer":
        raise HTTPException(422, "待分析消息不存在或不属于当前服务")
    if db.scalar(select(Job.id).where(Job.message_id == msg.id)):
        raise HTTPException(409, "该消息已经开始分析")
    attachments = _attachments_for_message(db, service, body.attachment_refs)
    visual_attachments = [
        item for item in attachments if item.mime.startswith(VISUAL_MIME_PREFIXES)
    ]
    if body.use_images and visual_attachments and not get_settings().llm_vision:
        raise HTTPException(409, "当前未启用图片或视频理解")
    msg.attachment_refs = [item.id for item in attachments]
    enqueue(db, service, msg, body.use_images and bool(visual_attachments))
    service.status = "in_progress"
    service.next_action = "正在分析本轮问题与材料"
    event(
        db,
        service,
        auth.owner,
        "analysis_started",
        "已提交本轮问题与材料进行分析",
    )
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/messages/{message_id}/speech-renders", response_model=SpeechRenderView)
def create_speech_render(
    message_id: str,
    db: DB,
    auth: Auth,
    segment: Annotated[int, Query(ge=0)] = 0,
):
    item = db.get(Message, message_id)
    service = db.get(Service, item.session_id) if item else None
    if not item or not service:
        raise HTTPException(404, "消息不存在或当前账号无权访问")
    get_service(db, service.service_ref, auth)
    try:
        return render_message(item, segment)
    except SpeechError as exc:
        status = (
            409
            if exc.code == "SPEECH_SOURCE_NOT_ALLOWED"
            else 404
            if exc.code == "SPEECH_SEGMENT_NOT_FOUND"
            else 422
        )
        if exc.code in {
            "SPEECH_NOT_CONFIGURED",
            "SPEECH_PROVIDER_UNAVAILABLE",
            "SPEECH_PROVIDER_INVALID_RESPONSE",
            "SPEECH_AUDIO_TOO_LARGE",
        }:
            status = 503
        raise HTTPException(status, {"code": exc.code, "message": exc.message}) from exc


@router.get(
    "/speech-renders/{media_id}",
    response_class=FileResponse,
    responses={
        200: {
            "description": "Authenticated WAV speech render",
            "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def read_speech_render(media_id: str, db: DB, auth: Auth):
    cached = cached_render(media_id)
    if not cached:
        raise HTTPException(404, "语音文件不存在")
    metadata, path = cached
    item = db.get(Message, metadata["message_id"])
    service = db.get(Service, item.session_id) if item else None
    if (
        not item
        or not service
        or item.session_id != metadata["session_id"]
        or item.role not in {"ai", "human", "system"}
    ):
        raise HTTPException(404, "语音文件不存在")
    get_service(db, service.service_ref, auth)
    return FileResponse(
        path,
        media_type="audio/wav",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/transcriptions", response_model=TranscriptionView)
def create_transcription(
    file: Annotated[UploadFile, File(description="录音文件，支持 webm/wav/mp4/ogg/mpeg，≤10 MB")],
    auth: Auth,
):
    settings = get_settings()
    if not settings.asr_configured:
        raise HTTPException(
            503,
            {"code": "ASR_NOT_CONFIGURED", "message": "云端语音识别服务尚未配置"},
        )
    try:
        audio_bytes = file.file.read()
    except Exception as exc:
        raise HTTPException(
            422,
            {"code": "ASR_AUDIO_READ_FAILED", "message": "无法读取录音文件"},
        ) from exc
    try:
        return transcribe(audio_bytes, file.content_type or "audio/webm")
    except TranscriptionError as exc:
        status = 503 if exc.code in {"ASR_PROVIDER_UNAVAILABLE", "ASR_NOT_CONFIGURED"} else 422
        raise HTTPException(status, {"code": exc.code, "message": exc.message}) from exc


@router.post("/content-images/generations", response_model=ContentImageView)
def create_content_image(body: ContentImageInput, db: DB, auth: Auth):
    seller(auth, db)
    try:
        return generate_content_image(
            body.prompt,
            body.purpose,
            body.size,
            body.input_image,
        )
    except ImageGenerationError as exc:
        status = 422 if exc.code == "IMAGE_INPUT_INVALID" else 503
        raise HTTPException(status, {"code": exc.code, "message": exc.message}) from exc


@router.get("/content-images/{content_id}", response_class=FileResponse)
def read_content_image(content_id: str, db: DB, auth: Auth):
    seller(auth, db)
    generated = generated_content(content_id)
    if not generated:
        raise HTTPException(404, "生成内容不存在")
    metadata, path = generated
    return FileResponse(
        path,
        media_type=metadata["mime"],
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-TraceWeave-Content-Class": "non-evidence",
        },
    )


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
        if not closure_allowed(db, service):
            raise HTTPException(409, "仍有未完成任务、业务单或人工处理，暂不能评价")
        if service.summary.get("rating") is not None:
            raise HTTPException(409, "本次服务已评价")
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
            if not current_work_item(db, service):
                request_handoff(
                    db,
                    service,
                    "工作人员主动接管服务",
                    reason_code="staff_takeover",
                )
            takeover(db, service, auth)
            cancel_runs(db, service)
        elif action == "renew":
            item = current_work_item(db, service, lock=True)
            if not item or item.owner_id != auth.user_id or item.status != "active":
                raise HTTPException(409, "人工工作项已更新，请刷新")
            item.lease_until = now() + timedelta(minutes=10)
            item.version += 1
            item.updated_at = now()
            service.lease_until = item.lease_until
        elif action in {"release", "transfer"}:
            target = db.get(User, body.target) if body.target else None
            if action == "transfer" and (not target or target.role != "seller"):
                raise HTTPException(422, "请选择有效的工作人员")
            item = current_work_item(db, service, lock=True)
            if not item or item.owner_id != auth.user_id or item.status != "active":
                raise HTTPException(409, "人工工作项已更新，请刷新")
            item.owner_id = target.id if target else None
            item.lease_until = now() + timedelta(minutes=10) if target else None
            item.status = "active" if target else "queued"
            item.version += 1
            item.updated_at = now()
            service.assignee = target.id if target else None
            service.lease_until = item.lease_until
            service.controller_epoch += 1
            service.handoff = True
            service.handoff_status = "queued"
            if action == "release" and not db.scalar(
                select(Task.id)
                .where(
                    Task.session_id == service.id,
                    Task.status.not_in(["completed", "rejected", "cancelled"]),
                )
                .limit(1)
            ):
                from app.db import ServiceCase

                if not db.scalar(
                    select(ServiceCase.id)
                    .where(
                        ServiceCase.session_id == service.id,
                        ServiceCase.status.not_in(["completed", "rejected", "cancelled"]),
                    )
                    .limit(1)
                ):
                    service.handoff = False
                    service.handoff_status = "released"
                    item.status = "resolved"
            service.status = "waiting_human"
            service.next_action = "等待工作人员处理，可继续补充信息"
        elif action == "summary":
            if not body.summary or any(len(v) > 4000 for v in body.summary.values()):
                raise HTTPException(422, "请填写有效摘要")
            service.summary = {**service.summary, **body.summary}
    elif action in {"handoff", "cancel_handoff", "close", "confirm", "cancel_task"}:
        owner_only(service, auth)
        if action == "handoff":
            request_handoff(db, service, "等待工作人员接手；你的问题和材料已保留")
        elif action == "cancel_handoff":
            if service.assignee:
                raise HTTPException(409, "工作人员已接手，请在沟通记录中联系")
            item = current_work_item(db, service, lock=True)
            if item and item.status in {"queued", "active"}:
                item.status = "cancelled"
                item.owner_id = None
                item.lease_until = None
                item.version += 1
                item.updated_at = now()
            service.handoff = False
            service.handoff_status = "cancelled"
            service.status = "open"
            service.next_action = "继续描述问题或查阅官方资料"
        elif action == "close":
            pending = db.scalar(
                select(Task.id)
                .where(
                    Task.session_id == service.id,
                    Task.status.not_in(["completed", "rejected", "cancelled"]),
                )
                .limit(1)
            )
            if pending or not closure_allowed(db, service):
                raise HTTPException(409, "仍有未完成方案，请先完成或取消")
            service.status = "closed"
            service.conversation_status = "closed"
            service.controller_epoch += 1
            service.next_action = "服务已结束，记录可随时查阅"
    elif action not in {"rate"}:
        raise HTTPException(409, "已结束服务请发起新问题")
    if action in {"confirm", "cancel_task", "resolve_task"}:
        task = db.get(Task, body.task_id)
        if not task or task.session_id != service.id:
            raise HTTPException(404, "方案不存在")
        if task.origin == "agent" and action in {"confirm", "cancel_task"}:
            raise HTTPException(409, "请通过当前动作卡确认或停止处理")
        if action == "confirm":
            if task.status != "pending" or task_phase(task) != "awaiting_confirmation":
                raise HTTPException(409, "方案状态已变化")
            task.status = "in_progress"
            task.state = {
                **task.state,
                "phase": (
                    "troubleshooting"
                    if task.kind == "troubleshoot"
                    else "waiting_external"
                ),
            }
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
            task.state = {**task.state, "phase": "cancelled"}
        else:
            if task.kind != "troubleshoot":
                raise HTTPException(409, "外部业务尚未接入，不能确认维修、退换或质保办理完成")
            raise HTTPException(422, "请使用结构化办结，提交结果码、证据引用和工作项版本")
        task.version += 1
        refresh_task_schedule(db, service.id)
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
    if action == "close":
        # 服务结束点：若 agent 曾因检索知识失败转人工，结束后自动沉淀工单
        from app.agent.ticket_deposit import trigger_deposit_after_close

        trigger_deposit_after_close(service.id)
    return detail_dto(db, service, auth)


def _controlled_work_item(
    db: DB,
    service: Service,
    auth: Auth,
    expected_version: int,
) -> StaffWorkItem:
    require_controller(service, auth)
    item = current_work_item(db, service, lock=True)
    if (
        not item
        or item.version != expected_version
        or item.status != "active"
        or item.owner_id != auth.user_id
    ):
        raise HTTPException(409, "人工工作项已更新，请刷新后重试")
    return item


@router.post("/services/{ref}/internal-drafts", status_code=201)
def save_internal_draft(
    ref: str,
    body: InternalDraftInput,
    request: Request,
    db: DB,
    auth: Auth,
):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    item = _controlled_work_item(db, service, auth, body.expected_work_item_version)
    for old in db.scalars(
        select(InternalDraft).where(
            InternalDraft.work_item_id == item.id,
            InternalDraft.status == "draft",
        )
    ):
        old.status = "superseded"
        old.version += 1
        old.updated_at = now()
    draft = InternalDraft(
        session_id=service.id,
        work_item_id=item.id,
        handoff_package_id=item.handoff_package_id,
        evidence_version=service.evidence_version,
        content=body.content,
        created_by=auth.user_id or "staff",
    )
    db.add(draft)
    event(db, service, auth.owner, "internal_draft_saved", "已保存工作人员内部草稿", private=True)
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/internal-drafts/{draft_id}/send")
def send_internal_draft(
    ref: str,
    draft_id: str,
    body: InternalDraftSend,
    request: Request,
    db: DB,
    auth: Auth,
):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    item = _controlled_work_item(db, service, auth, body.expected_work_item_version)
    draft = db.get(InternalDraft, draft_id)
    if (
        not draft
        or draft.session_id != service.id
        or draft.work_item_id != item.id
        or draft.version != body.expected_draft_version
        or draft.status != "draft"
    ):
        raise HTTPException(409, "内部草稿已更新，请重新生成或编辑")
    if (
        draft.handoff_package_id != item.handoff_package_id
        or draft.evidence_version != service.evidence_version
    ):
        raise HTTPException(409, "交接包或证据已更新，旧草稿不能直接发送")
    message(db, service, "human", draft.content)
    draft.status = "sent"
    draft.version += 1
    draft.updated_at = now()
    service.status = "waiting_user"
    service.next_action = "查看工作人员回复并反馈"
    event(
        db,
        service,
        auth.owner,
        "internal_draft_sent",
        "工作人员已确认并发送回复",
        payload={"draft_id": draft.id, "work_item_id": item.id},
    )
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/work-item-actions")
def execute_work_item_action(
    ref: str,
    body: WorkItemAction,
    request: Request,
    db: DB,
    auth: Auth,
):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    item = _controlled_work_item(db, service, auth, body.expected_work_item_version)
    package = db.get(HandoffPackage, item.handoff_package_id)
    if not package:
        raise HTTPException(409, "人工工作项缺少当前交接包")
    option = validate_action(item, package, body.action_id)
    if body.action_id.startswith("request_material:"):
        service.status = "waiting_user"
        service.next_action = "等待买家补充：" + "、".join(option["missing_materials"])
    elif body.action_id.startswith("review_case:"):
        service.next_action = "工作人员正在核验关联业务单及回执"
    else:
        service.next_action = "工作人员正在填写结构化办结结果"
    event(
        db,
        service,
        auth.owner,
        "work_item_action_selected",
        option["label"],
        private=True,
        payload={"work_item_id": item.id, "action_id": body.action_id},
    )
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/work-item-resolution")
def resolve_work_item(
    ref: str,
    body: WorkItemResolution,
    request: Request,
    db: DB,
    auth: Auth,
):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    item = _controlled_work_item(db, service, auth, body.expected_work_item_version)
    if len(set(body.resolved_task_ids)) != len(body.resolved_task_ids):
        raise HTTPException(422, "办结任务不能重复")
    if not valid_resolution_evidence(db, service, body.evidence_refs):
        raise HTTPException(422, "办结证据必须引用当前服务中可核验的材料或证据来源")
    pending_tasks = list(
        db.scalars(
            select(Task).where(
                Task.session_id == service.id,
                Task.status.not_in(["completed", "rejected", "cancelled"]),
            )
        )
    )
    pending_ids = {task.id for task in pending_tasks}
    if set(body.resolved_task_ids) != pending_ids:
        raise HTTPException(409, "结构化办结必须覆盖当前全部未决任务")
    pending_cases = list(
        db.scalars(
            select(ServiceCase).where(
                ServiceCase.session_id == service.id,
                ServiceCase.status.not_in(["completed", "rejected", "cancelled"]),
            )
        )
    )
    if pending_cases:
        raise HTTPException(409, "仍有关联业务单未终结，不能办结人工工作项")
    for task in pending_tasks:
        if task.state.get("missing_fields"):
            raise HTTPException(409, f"任务 {task.id} 仍缺少必需材料")
        task.status = {
            "duplicate_request": "cancelled",
            "unable_to_resolve": "rejected",
        }.get(body.resolution_code, "completed")
        task.resolution = body.resolution_summary
        task.state = {
            **task.state,
            "resolution_code": body.resolution_code,
            "resolution_evidence_refs": body.evidence_refs,
            "resolved_by": auth.user_id,
        }
        task.version += 1
    item.status = "resolved"
    item.owner_id = None
    item.lease_until = None
    item.resolution_code = body.resolution_code
    item.resolution_summary = body.resolution_summary
    item.resolution_evidence_refs = body.evidence_refs
    item.version += 1
    item.updated_at = now()
    suggestion = suggest_from_resolution(db, service, item, auth.user_id)
    for draft in db.scalars(
        select(InternalDraft).where(
            InternalDraft.work_item_id == item.id,
            InternalDraft.status == "draft",
        )
    ):
        draft.status = "superseded"
        draft.version += 1
        draft.updated_at = now()
    service.assignee = None
    service.lease_until = None
    service.handoff = False
    service.handoff_status = "completed"
    service.controller_epoch += 1
    service.status = "waiting_user"
    service.conversation_status = "waiting_user"
    service.next_action = "人工处理已办结，请确认问题是否解决"
    event(
        db,
        service,
        auth.owner,
        "work_item_resolved",
        body.resolution_summary,
        payload={
            "work_item_id": item.id,
            "knowledge_suggestion_id": suggestion.id,
            "resolution_code": body.resolution_code,
            "evidence_refs": body.evidence_refs,
            "resolved_task_ids": body.resolved_task_ids,
        },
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
            status="pending",
            state={"phase": "awaiting_confirmation"},
        )
    )
    service.status = "waiting_user"
    service.next_action = "查看并确认工作人员提出的处理方案"
    event(db, service, auth.owner, "proposal", f"已提出方案：{body.title}")
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024


@router.post("/services/{ref}/attachments")
async def upload(
    ref: str, request: Request, db: DB, auth: Auth, file: Annotated[UploadFile, File()]
):
    data = await file.read(MAX_ATTACHMENT_BYTES + 1)
    await file.close()
    if not data or len(data) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(413, f"请选择不超过 {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB 的附件")
    mime = ""
    try:
        if data.startswith(b"%PDF-"):
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or not reader.pages:
                raise ValueError()
            mime = "application/pdf"
        elif (
            len(data) > 16
            and data[4:8] == b"ftyp"
            and any(box in data for box in (b"moov", b"mdat"))
        ):
            mime = "video/mp4"
            validate_video_bytes(data, ".mp4")
        elif data.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in data[:4096].lower():
            mime = "video/webm"
            validate_video_bytes(data, ".webm")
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
        MediaPreparationError,
    ) as exc:
        raise HTTPException(415, "支持有效的 JPG、PNG、WebP、MP4、WebM 或非加密 PDF") from exc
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
            select(func.count()).select_from(Attachment).where(Attachment.session_id == service.id)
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


@router.post("/services/{ref}/attachments/staged")
def attach_staged(ref: str, body: StagedAttachment, request: Request, db: DB, auth: Auth):
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    owner_only(service, auth)
    if previous:
        return detail_dto(db, service, auth)
    if service.status == "closed":
        raise HTTPException(409, "服务已结束")
    if (
        db.scalar(
            select(func.count()).select_from(Attachment).where(Attachment.session_id == service.id)
        )
        >= 12
    ):
        raise HTTPException(409, "每项服务最多保存 12 个附件")
    try:
        staged = resolve_staged_upload(body.token, auth.owner)
    except StagedUploadUnavailable as exc:
        raise HTTPException(404, "图片暂存已失效，请重新选择图片") from exc
    item = Attachment(
        session_id=service.id,
        name=staged.name,
        mime=staged.mime,
        size=staged.size,
        sha256=staged.sha256,
    )
    db.add(item)
    db.flush()
    folder = Path(get_settings().upload_dir)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / item.id
    try:
        staged.path.replace(target)
    except FileNotFoundError as exc:
        raise HTTPException(409, "图片暂存已被使用，请重新选择图片") from exc
    target.chmod(0o600)
    event(db, service, auth.owner, "attachment", f"已上传材料：{item.name}")
    record_command(db, key, fingerprint, service)
    try:
        db.commit()
    except Exception:
        if target.is_file() and not staged.path.exists():
            target.replace(staged.path)
        raise
    discard_staged_upload(staged, include_data=False)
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
                    staff = is_seller(login, stream_db)
                    from app.service import PUBLIC_STAGE_LABELS

                    payload = {
                        "schema_version": "1.0",
                        "event_id": cursor,
                        "session_ref": ref,
                        "event_type": row.kind,
                        "audience": "staff" if staff else "buyer",
                        "created_at": row.created_at.isoformat(),
                        "payload": {
                            "state_version": row.payload.get("state_version", 0),
                            "description": (
                                PUBLIC_STAGE_LABELS.get(row.detail, "正在处理")
                                if row.kind == "public_stage_changed" and not staff
                                else row.detail
                            ),
                            **{
                                k: v
                                for k, v in row.payload.items()
                                if k in {"run_id", "run_version", "run_status", "public_stage"}
                            },
                        },
                    }
                    yield f"id: {cursor}\nevent: changed\ndata: {json.dumps(payload)}\n\n"
            yield ": heartbeat\n\n"
            await asyncio.sleep(get_settings().event_poll_interval_seconds)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/staff/services", response_model=list[StaffServiceSummaryView])
def queue(db: DB, auth: Auth):
    seller(auth, db)
    services = list(
        db.scalars(
            select(Service).order_by(Service.updated_at.desc()).limit(300),
        )
    )
    replies = latest_public_replies(db, services)
    return [
        staff_summary_dto(db, service, auth, replies.get(service.id))
        for service in services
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
        "resources": search_catalog_resources(q, kind),
        "passages": retrieve(db, q) if q else [],
    }


@router.post("/products/identify")
async def identify_product(
    auth: Auth,
    files: Annotated[list[UploadFile] | None, File()] = None,
    extra_text: Annotated[str, Form()] = "",
    product_category: Annotated[str | None, Form()] = None,
    upload_tokens: Annotated[list[str] | None, Form()] = None,
):
    files = files or []
    upload_tokens = upload_tokens or []
    if bool(files) == bool(upload_tokens):
        raise HTTPException(422, "请提供至少一张图片")
    if max(len(files), len(upload_tokens)) > 4:
        raise HTTPException(422, "每次最多识别 4 张图片")
    staged_uploads: list[StagedUpload] = []
    created_uploads: list[StagedUpload] = []
    succeeded = False
    try:
        if upload_tokens:
            try:
                staged_uploads = [
                    resolve_staged_upload(token, auth.owner) for token in upload_tokens
                ]
            except StagedUploadUnavailable as exc:
                raise HTTPException(404, "图片暂存已失效，请重新选择图片") from exc
        for upload in files:
            try:
                data = await upload.read(MAX_ATTACHMENT_BYTES + 1)
            finally:
                await upload.close()
            if not data or len(data) > MAX_ATTACHMENT_BYTES:
                raise HTTPException(
                    413,
                    f"请选择不超过 {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB 的附件",
                )
            try:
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
                UnidentifiedImageError,
                Image.DecompressionBombError,
            ) as exc:
                raise HTTPException(415, "支持有效的 JPG、PNG 或 WebP 图片") from exc
            suffix = Path(upload.filename or "").suffix.lower()
            if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
                suffix = ""
            staged = stage_upload(
                auth.owner,
                Path(upload.filename or f"图片{suffix}").name,
                mime,
                data,
            )
            staged_uploads.append(staged)
            created_uploads.append(staged)
        result = (
            await identify_products(
                [item.path for item in staged_uploads],
                extra_text,
                product_category,
            )
            if product_category
            else await identify_products([item.path for item in staged_uploads], extra_text)
        )
        result["uploads"] = [item.public_view() for item in staged_uploads]
        succeeded = True
        return result
    finally:
        if not succeeded:
            for item in created_uploads:
                discard_staged_upload(item)


@router.get("/products")
def products(
    q: str = Query(default="", max_length=200),
    category: str = Query(default="", max_length=100),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=24, ge=1, le=100),
):
    try:
        return search_products(q, category, offset, limit)
    except CatalogUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/products/{identifier}/image")
def read_product_image(identifier: str):
    product = find_product(identifier)
    if not product:
        raise HTTPException(404, "产品不存在")
    try:
        path, media_type = product_image(product)
    except ProductImageUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    except CatalogUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


@router.get("/products/{identifier}")
def read_product(identifier: str):
    try:
        product = find_product(identifier)
        if not product:
            raise HTTPException(404, "产品不存在")
        return product_dto(product, include_resources=True)
    except CatalogUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/integrations/orders")
def order_lookup(
    db: DB,
    auth: Auth,
    order_ref: str = Query(min_length=1, max_length=64),
):
    seller(auth, db)
    order = db.get(SandboxOrder, order_ref)
    if not order:
        raise HTTPException(404, "比赛沙箱中未找到该订单")
    lines = db.scalars(
        select(SandboxOrderLine)
        .where(SandboxOrderLine.order_ref == order.order_ref)
        .order_by(SandboxOrderLine.source_row)
    )
    return {
        "mode": "sandbox",
        "status": "found",
        "order": {
            "order_ref": order.order_ref,
            "shipping_address": order.shipping_address,
            "data_classification": order.data_classification,
            "line_items": [
                {
                    "line_id": line.id,
                    "sku": line.sku,
                    "product_description": line.product_description,
                    "quantity": line.quantity,
                    "purchase_date": line.purchase_date,
                    "warranty_end_date": line.warranty_end_date,
                    "order_status": line.order_status,
                    "carrier": line.carrier,
                    "tracking_number": line.tracking_number,
                    "tracking_status": line.tracking_status,
                    "shipped_at": line.shipped_at,
                    "amount": line.amount,
                }
                for line in lines
            ],
        },
        "can_execute_business_action": False,
        "notice": "比赛虚拟数据，只能用于查询演示；退换货、退款和物流办理仍需转人工。",
    }


@router.get("/integrations/dealers")
def dealer_lookup(
    db: DB,
    auth: Auth,
    country: str = Query(min_length=2, max_length=20),
    seller_name: str = Query(min_length=1, max_length=200),
):
    seller(auth, db)
    country = country.strip().upper()
    casefold_name = " ".join(unicodedata.normalize("NFKC", seller_name).split()).casefold()
    rows = db.scalars(
        select(AuthorizedDealer)
        .where(AuthorizedDealer.country == country)
        .order_by(AuthorizedDealer.canonical_name)
    ).all()
    exact = next((row for row in rows if row.casefold_name == casefold_name), None)
    if exact:
        return {
            "status": "authorized",
            "match_type": "country_and_name_exact",
            "dealer": {
                "id": exact.id,
                "country": exact.country,
                "name": exact.canonical_name,
            },
            "candidates": [],
        }

    normalized = normalize_dealer_name(seller_name)
    candidates = sorted(
        (
            (
                SequenceMatcher(
                    None,
                    normalized,
                    row.normalized_name or normalize_dealer_name(row.canonical_name),
                ).ratio(),
                row,
            )
            for row in rows
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    candidates = [item for item in candidates[:5] if item[0] >= 0.55]
    return {
        "status": "ambiguous" if candidates else "not_found",
        "match_type": "fuzzy_candidates_require_review" if candidates else "none",
        "dealer": None,
        "candidates": [
            {
                "id": row.id,
                "country": row.country,
                "name": row.canonical_name,
                "similarity": round(score, 4),
            }
            for score, row in candidates
        ],
    }


@router.get("/integrations/{name}")
def integration(name: str, auth: Auth):
    raise HTTPException(
        503,
        {
            "code": "INTEGRATION_NOT_CONFIGURED",
            "message": {
                "orders": "订单与质保系统尚未接入，暂不能验证归属或查询订单",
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
        "permission_class": k.permission_class,
        "rights": k.rights,
        "redaction": k.redaction,
        "evaluation": k.evaluation,
        "created_by": k.created_by,
        "submitted_by": k.submitted_by,
        "reviewed_by": k.reviewed_by,
        "evaluated_by": k.evaluated_by,
        "published_by": k.published_by,
        "publication_version": k.publication_version,
        "source_session_id": k.source_session_id,
        "source_work_item_id": k.source_work_item_id,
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
        created_by=auth.user_id,
        permission_class="internal_candidate",
        rights={"status": "pending", "basis": "manual_candidate"},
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
    action = "evaluate" if body.action == "check" else body.action
    if body.action == "reject":
        if item.state in {"published", "rolled_back", "rejected"}:
            raise HTTPException(409, "当前状态不能驳回")
        item.state = "rejected"
    else:
        transitions = {
            "submit": ("draft", "submitted"),
            "review": ("submitted", "review"),
            "evaluate": ("review", "checked"),
            "publish": ("checked", "published"),
            "rollback": ("published", "rolled_back"),
        }
        before, after = transitions[action]
        if item.state != before:
            raise HTTPException(409, "请按提交、审核、评测、发布顺序处理")
        actor = auth.user_id
        if action == "submit":
            if not body.rights_confirmed or not body.redaction_confirmed:
                raise HTTPException(409, "提交前必须确认使用许可与脱敏结果")
            item.permission_class = "publishable"
            item.rights = {
                **item.rights,
                "status": "approved",
                "confirmed_by": actor,
                "confirmed_at": now().isoformat(),
            }
            item.submitted_by = actor
            item.submitted_at = now()
        elif action == "review":
            if actor in {item.created_by, item.submitted_by}:
                raise HTTPException(409, "审核人必须独立于候选创建与提交人")
            item.reviewed_by = actor
            item.reviewed_at = now()
        elif action == "evaluate":
            item.checks = checks(db, item)
            item.evaluation = evaluate_knowledge(item, db)
            item.evaluated_by = actor
            item.evaluated_at = now()
            if not item.evaluation["passed"]:
                item.version += 1
                db.commit()
                raise HTTPException(409, "来源、隐私、许可或离线评测未通过")
        elif action == "publish":
            if actor in {item.created_by, item.submitted_by, item.reviewed_by}:
                raise HTTPException(409, "发布人必须独立于创建、提交与审核人")
            if not item.evaluation.get("passed"):
                raise HTTPException(409, "知识候选尚未通过离线评测")
            publish_knowledge(db, item, actor)
            item.published_by = actor
            item.published_at = now()
        elif action == "rollback":
            if not rollback_knowledge(db, item, actor):
                raise HTTPException(409, "没有可回滚的活动发布清单")
        item.state = after
    item.version += 1
    item.updated_at = now()
    item.history = [
        *item.history,
        {
            "action": action,
            "reason": body.reason,
            "actor": auth.user_id,
            "at": now().isoformat(),
            "version": item.version,
        },
    ]
    if body.action in {"publish", "rollback"}:
        db.flush()
        manifest = build_and_activate_manifest(
            db,
            actor=auth.user_id,
            reason=f"knowledge:{body.action}:{item.id}:v{item.version}",
        )
        item.history = [
            *item.history,
            {
                "action": "index_release",
                "index_version": manifest.index_version,
                "manifest_sha256": manifest.manifest_sha256,
                "actor": auth.user_id,
                "at": now().isoformat(),
            },
        ]
    db.commit()
    return knowledge_dto(item)


@router.get("/staff/metrics")
def metrics(db: DB, auth: Auth, days: int = Query(default=30, ge=1, le=365)):
    seller(auth, db)
    cutoff = now() - timedelta(days=days)
    statuses = dict(
        db.execute(
            select(Service.status, func.count())
            .where(Service.updated_at >= cutoff)
            .group_by(Service.status)
        ).all()
    )
    ratings = [
        service.summary["rating"]
        for service in db.scalars(select(Service).where(Service.updated_at >= cutoff))
        if service.summary.get("rating")
    ]
    gate_statuses = dict(
        db.execute(
            select(GateDecision.decision, func.count())
            .where(GateDecision.created_at >= cutoff)
            .group_by(GateDecision.decision)
        ).all()
    )
    tool_statuses = dict(
        db.execute(
            select(ToolRun.status, func.count())
            .where(ToolRun.started_at >= cutoff)
            .group_by(ToolRun.status)
        ).all()
    )
    tool_latency = db.scalar(
        select(func.avg(ToolRun.duration_ms)).where(
            ToolRun.duration_ms.is_not(None),
            ToolRun.started_at >= cutoff,
        )
    )
    return {
        "services": sum(statuses.values()),
        "by_status": statuses,
        "messages": db.scalar(
            select(func.count()).select_from(Message).where(Message.created_at >= cutoff)
        ),
        "knowledge_published": db.scalar(
            select(func.count())
            .select_from(Knowledge)
            .where(
                Knowledge.state == "published",
                Knowledge.updated_at >= cutoff,
            ),
        ),
        "ratings_count": len(ratings),
        "rating_average": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "gates": {
            "total": sum(gate_statuses.values()),
            "by_decision": gate_statuses,
            "allow_rate": (
                gate_statuses.get("allow", 0) / sum(gate_statuses.values())
                if gate_statuses
                else None
            ),
        },
        "tools": {
            "total": sum(tool_statuses.values()),
            "by_status": tool_statuses,
            "average_duration_ms": round(float(tool_latency), 2)
            if tool_latency is not None
            else None,
        },
        "measured_at": now(),
        "scope": f"最近 {days} 天更新的服务",
    }
