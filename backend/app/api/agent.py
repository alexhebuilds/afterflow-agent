"""Typed buyer commands and staff operations for the bounded service graph."""

import hashlib
import json
import secrets
from datetime import date, timedelta

from fastapi import APIRouter, Header, HTTPException, Request, Response
from sqlalchemy import select

from app.agent.audit import append_decision_event, verify_chain
from app.agent.dealer_skill import current_product
from app.agent.domain import (
    TERMINAL,
    cancel_runs,
    closure_allowed,
    commit_proposal,
    dealer_status,
    facts,
    grant_for,
    invalidate_product,
    known_product,
    put_fact,
    request_handoff,
    sha,
    value,
)
from app.agent.schemas import (
    CaseConfirmation,
    CaseReview,
    ConfirmationChallenge,
    DealerIntakeInput,
    ExternalCaseSubmit,
    ExternalCaseSync,
    GovernanceReview,
    GrantInput,
    MaterialInput,
    PurchaseReviewDecision,
    PurchaseVerification,
    RulePackageCreate,
    RunControl,
    SandboxCaseTransition,
    SatisfactionInput,
    SOPPublish,
    StepFeedback,
    TicketDepositInput,
)
from app.agent.task_graph import refresh_task_schedule
from app.agent.ticket_deposit import (
    revoke_ticket_deposit,
    run_ticket_deposit,
    ticket_deposit_status,
    trigger_deposit_after_close,
)
from app.agent.views import ChallengeView, TicketDepositView
from app.auth import DB, Auth, seller
from app.care import upsert_preference
from app.config import get_settings
from app.db import (
    SOP,
    Attachment,
    CaseOperation,
    CaseProposal,
    DecisionEvent,
    Document,
    GateDecision,
    Job,
    NodeExecution,
    OrderGrant,
    RulePackage,
    RuleRun,
    RunAttempt,
    Service,
    ServiceCase,
    Task,
    ToolRun,
    now,
)
from app.knowledge_release import build_and_activate_manifest
from app.model import enqueue
from app.product_scope import category_options
from app.reliable_delivery import (
    accept_inbox,
    deliver_outbox_event,
    enqueue_case_event,
    process_inbox,
    valid_signature,
)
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
)

router = APIRouter()


def begin(ref, body, request, db, auth, buyer=True):
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if buyer:
        owner_only(service, auth)
    else:
        seller(auth, db)
    if not previous:
        check_version(service, body.expected_version)
    return service, key, fingerprint, previous


def finish(db, service, auth, key, fingerprint, kind, detail):
    refresh_task_schedule(db, service.id)
    event(db, service, auth.owner, kind, detail)
    record_command(db, key, fingerprint, service)
    db.commit()
    return detail_dto(db, service, auth)


def mark_purchase_review_pending(service, proof_id: str) -> None:
    previous = dict(service.agent_state.get("purchase_review") or {})
    submitted_at = (
        previous.get("submitted_at")
        if previous.get("proof_id") == proof_id and previous.get("status") == "pending"
        else now().isoformat()
    )
    service.agent_state = {
        **service.agent_state,
        "purchase_review": {
            "status": "pending",
            "proof_id": proof_id,
            "submitted_at": submitted_at,
            "updated_at": now().isoformat(),
            "conversation_controller": "ai",
        },
    }


def complete_purchase_review(
    db,
    service,
    auth,
    *,
    proof_id: str,
    status: str,
    note: str,
) -> None:
    previous = dict(service.agent_state.get("purchase_review") or {})
    service.agent_state = {
        **service.agent_state,
        "purchase_review": {
            **previous,
            "status": status,
            "proof_id": proof_id,
            "updated_at": now().isoformat(),
            "reviewed_by": auth.user_id,
            "note": note,
            "conversation_controller": "ai" if not service.handoff else "staff",
        },
    }
    append_decision_event(
        db,
        service.id,
        "purchase_proof_reviewed",
        {"status": status, "proof_id": proof_id, "note": note},
        actor=auth.user_id or auth.owner,
    )
    if status == "approved" and not service.handoff:
        resume = message(
            db,
            service,
            "system",
            "购买凭证后台核验已通过，正在继续处理当前退换货请求。",
        )
        enqueue(db, service, resume)


@router.post("/services/{ref}/materials")
def material(ref: str, body: MaterialInput, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    data = body.value
    source_id = f"command:{key}"
    resume_attachment_refs: list[str] = []
    resume_with_images = False
    if body.field == "product":
        if not known_product(data):
            raise HTTPException(422, "请从确认的产品型号中选择")
        invalidate_product(db, service, data, source_id)
        conflict = facts(db, service).get("visual_product_conflict")
        if conflict and conflict.status == "conflict":
            put_fact(
                db,
                service,
                "visual_product_conflict",
                None,
                source_id,
                kind="user_confirmation",
                status="missing",
                confidence_bps=0,
                confidence_method="visual-text-conflict-resolved.v1",
            )
    elif body.field == "product_category":
        if data not in category_options():
            raise HTTPException(422, "请从提供的产品大类中选择")
        put_fact(db, service, body.field, data, source_id)
        pending = service.agent_state.get("pending_product_category") or {}
        candidate_refs = list(dict.fromkeys(pending.get("attachment_refs") or []))[:8]
        if candidate_refs:
            attachments = list(
                db.scalars(
                    select(Attachment).where(
                        Attachment.session_id == service.id,
                        Attachment.id.in_(candidate_refs),
                    )
                )
            )
            by_id = {item.id: item for item in attachments}
            resume_attachment_refs = [
                item_id
                for item_id in candidate_refs
                if item_id in by_id
                and (
                    by_id[item_id].mime.startswith("image/")
                    or by_id[item_id].mime.startswith("video/")
                )
            ]
            resume_with_images = bool(resume_attachment_refs)
    elif body.field == "purchase_date":
        try:
            purchase_date = date.fromisoformat(data)
        except ValueError as exc:
            raise HTTPException(422, "购买日期必须使用 YYYY-MM-DD 格式") from exc
        if purchase_date > date.today():
            raise HTTPException(422, "购买日期不能晚于今天")
        put_fact(db, service, body.field, data, source_id)
    elif body.field == "received":
        if data not in {"received", "not_received"}:
            raise HTTPException(422, "请明确反馈是否收到")
        put_fact(db, service, body.field, data == "received", source_id)
    elif body.field == "address":
        if not body.redacted or "***" not in data:
            raise HTTPException(422, "请使用带 *** 的脱敏地址摘要")
        put_fact(
            db,
            service,
            body.field,
            {"address_ref": source_id, "version": 1, "summary": data},
            source_id,
        )
    elif body.field in {"purchase_proof", "fault_evidence"}:
        item = db.get(Attachment, data)
        if not item or item.session_id != service.id:
            raise HTTPException(404, "材料不存在")
        if body.field == "fault_evidence" and not item.mime.startswith("image/"):
            raise HTTPException(422, "请选择相关图片作为举证材料")
        put_fact(db, service, body.field, item.id, item.id)
        if body.field == "purchase_proof":
            mark_purchase_review_pending(service, item.id)
    elif body.field == "line_id":
        order_ref = value(facts(db, service), "order_ref")
        grant = grant_for(db, service, order_ref)
        if not grant:
            raise HTTPException(409, "请先核验订单归属")
        result = value(facts(db, service), "order_result", verified=True) or {}
        if result.get("status") != "found":
            raise HTTPException(409, "请先完成当前授权范围内的订单查询")
        if data not in {line["line_id"] for line in result["lines"]}:
            raise HTTPException(404, "当前授权范围中没有此订单行")
        put_fact(db, service, body.field, data, source_id)
    else:
        put_fact(
            db, service, body.field, data.upper() if body.field == "country" else data, source_id
        )
    service.agent_state = {
        **service.agent_state,
        "action_card": None,
        "pending_product_category": (
            None
            if body.field == "product_category"
            else service.agent_state.get("pending_product_category")
        ),
    }
    msg = message(
        db,
        service,
        "buyer",
        (
            f"确认型号 {data}"
            if body.field == "product"
            else f"确认产品大类 {data}，请继续识别图片中的具体产品。"
            if body.field == "product_category"
            else f"已提交{body.field}信息"
        ),
        attachment_refs=resume_attachment_refs,
    )
    enqueue(db, service, msg, use_images=resume_with_images)
    return finish(db, service, auth, key, fingerprint, "material_confirmed", "已保存确认信息")


@router.post("/services/{ref}/dealer-intake")
def dealer_intake(
    ref: str,
    body: DealerIntakeInput,
    request: Request,
    db: DB,
    auth: Auth,
):
    """Confirm a dealer card into current-service evidence, with optional narrow preferences."""

    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    card = service.agent_state.get("action_card") or {}
    if card.get("kind") != "dealer" or card.get("id") != body.card_id:
        raise HTTPException(409, "经销商信息卡已更新，请刷新后重新确认")
    proof = db.get(Attachment, body.proof_id)
    if not proof or proof.session_id != service.id:
        raise HTTPException(404, "购买凭证材料不存在")
    try:
        purchase_date = date.fromisoformat(body.purchase_date)
    except ValueError as exc:
        raise HTTPException(422, "购买日期必须使用 YYYY-MM-DD 格式") from exc
    if purchase_date > date.today():
        raise HTTPException(422, "购买日期不能晚于今天")
    if (body.remember_region or body.remember_product) and not auth.user_id:
        raise HTTPException(403, "登录买家后才能保存跨服务偏好")

    source_id = f"command:{key}"
    put_fact(db, service, "country", body.country.upper(), source_id)
    put_fact(db, service, "seller", body.seller_name.strip(), source_id)
    put_fact(db, service, "purchase_date", body.purchase_date, source_id)
    put_fact(db, service, "purchase_proof", proof.id, proof.id)
    mark_purchase_review_pending(service, proof.id)

    product = current_product(facts(db, service))
    if body.remember_region:
        upsert_preference(
            db,
            auth.owner,
            "region",
            {"country": body.country.upper()},
            body.card_id,
        )
    if body.remember_product:
        if not product:
            raise HTTPException(409, "产品型号尚未确认，暂时不能保存最近产品偏好")
        upsert_preference(
            db,
            auth.owner,
            "recent_product",
            {"product_number": product},
            body.card_id,
        )

    service.agent_state = {**service.agent_state, "action_card": None}
    msg = message(db, service, "buyer", "已提交经销商购买信息")
    enqueue(db, service, msg)
    return finish(
        db,
        service,
        auth,
        key,
        fingerprint,
        "dealer_intake_confirmed",
        "已保存本服务购买信息",
    )


@router.post("/services/{ref}/step-feedback")
def feedback(ref: str, body: StepFeedback, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    task = db.get(Task, body.task_id)
    if not task or task.session_id != service.id or task.origin != "agent":
        raise HTTPException(404, "排障任务不存在")
    if task.state.get("issued_step_id") != body.step_id or task.status in TERMINAL:
        raise HTTPException(409, "该步骤已变化，请查看当前步骤")
    sop = db.get(SOP, task.state["sop_id"])
    from app.agent.domain import sop_valid

    if not sop or not sop_valid(db, sop, service) or sop.version != task.state["sop_version"]:
        raise HTTPException(409, "排障来源已变化，需重新核验")
    state = {**task.state, "last_feedback": body.result}
    index = state.get("step_index", 0)
    step = sop.steps[index]
    configured_next = step.get("next_by_result", {}).get(body.result)
    if body.result == "resolved":
        task.status = "completed"
        task.resolution = "买家明确反馈排障后恢复"
        state["issued_step_id"] = None
        service.automation_outcome = "resolved"
    elif body.result == "not_resolved":
        state["tried_step_ids"] = [*state.get("tried_step_ids", []), body.step_id]
        state["step_index"] = state.get("step_index", 0) + 1
        state["sop_exhausted"] = state["step_index"] >= min(5, len(sop.steps))
        state["issued_step_id"] = None
    elif body.result == "unsafe":
        request_handoff(db, service, "请停止当前操作，等待工作人员处理")
    elif body.result == "not_tried":
        state["not_tried_count"] = state.get("not_tried_count", 0) + 1
        if state["not_tried_count"] >= 2:
            request_handoff(db, service, "当前步骤仍未能执行，等待工作人员协助")
    if isinstance(configured_next, int) and body.result not in {"resolved", "unsafe"}:
        state["step_index"] = configured_next
        state["sop_exhausted"] = False
        state["issued_step_id"] = None
    elif configured_next == "complete":
        task.status = "completed"
        task.resolution = "已按已审核 SOP 的结果分支结束"
        state["issued_step_id"] = None
    elif configured_next == "handoff":
        request_handoff(db, service, "已按排障规则转交工作人员继续处理")
    feedback_ref = f"command:{key}"
    updated_hypotheses = []
    for hypothesis in state.get("diagnostic_hypotheses", []):
        if sop.id not in hypothesis.get("sop_refs", []):
            updated_hypotheses.append(hypothesis)
            continue
        item = {**hypothesis}
        next_tests = [
            test_id for test_id in item.get("next_test_ids", []) if test_id != body.step_id
        ]
        if body.result == "resolved":
            item["status"] = "supported"
            item["supporting_evidence_refs"] = list(
                dict.fromkeys([*item.get("supporting_evidence_refs", []), feedback_ref])
            )[-20:]
            item["unverified_conditions"] = []
        elif body.result == "not_resolved":
            item["contradicting_evidence_refs"] = list(
                dict.fromkeys([*item.get("contradicting_evidence_refs", []), feedback_ref])
            )[-20:]
            item["status"] = "needs_expert" if state.get("sop_exhausted") else "open"
            if not state.get("sop_exhausted") and state.get("step_index", 0) < len(sop.steps):
                next_tests.append(f"{sop.id}:{sop.version}:{state['step_index']}")
        elif body.result == "unsafe":
            item["status"] = "needs_expert"
        else:
            item["unverified_conditions"] = list(
                dict.fromkeys([*item.get("unverified_conditions", []), "当前步骤尚未执行"])
            )[-20:]
        item["next_test_ids"] = list(dict.fromkeys(next_tests))[:10]
        updated_hypotheses.append(item)
    state["diagnostic_hypotheses"] = updated_hypotheses
    task.state = state
    task.version += 1
    put_fact(db, service, "diagnosis", {"task_id": task.id, "feedback": body.result}, feedback_ref)
    msg = message(
        db,
        service,
        "buyer",
        {
            "resolved": "完成步骤后已恢复",
            "not_resolved": "完成步骤后仍未恢复",
            "not_tried": "尚未尝试该步骤",
            "unsafe": "此步骤无法安全执行",
        }[body.result],
    )
    enqueue(db, service, msg)
    return finish(db, service, auth, key, fingerprint, "step_feedback", "已记录步骤反馈")


@router.post("/services/{ref}/order-grants")
def grant(ref: str, body: GrantInput, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth, buyer=False)
    if previous:
        return detail_dto(db, service, auth)
    proof = db.get(Attachment, body.proof_id)
    if not proof or proof.session_id != service.id:
        raise HTTPException(404, "用于归属核验的凭证不存在")
    for existing in db.scalars(select(OrderGrant).where(OrderGrant.session_id == service.id)):
        existing.revoked = True
        existing.version += 1
    db.add(
        OrderGrant(
            session_id=service.id,
            owner=service.owner,
            order_ref=body.order_ref,
            proof_id=proof.id,
            verified_by=auth.user_id,
            expires=now() + timedelta(hours=1),
        )
    )
    put_fact(db, service, "order_ref", body.order_ref, proof.id, kind="staff_verified")
    put_fact(db, service, "purchase_proof", proof.id, proof.id, kind="staff_verified")
    complete_purchase_review(
        db, service, auth, proof_id=proof.id, status="approved", note=body.verification_note
    )
    return finish(
        db, service, auth, key, fingerprint, "order_access_granted", "工作人员已核验订单用途授权"
    )


@router.post("/services/{ref}/revoke-order-access")
def revoke(ref: str, body: RunControl, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    for grant in db.scalars(select(OrderGrant).where(OrderGrant.session_id == service.id)):
        grant.revoked = True
        grant.version += 1
    for e in facts(db, service).values():
        if e.field in {"order_result", "line_id"}:
            e.status = "missing"
            e.value = {}
            e.confidence_bps = 0
            e.confidence_method = "authorization_revoked.v1"
            e.version += 1
    service.evidence_version += 1
    append_decision_event(
        db,
        service.id,
        "sensitive_access_revoked",
        {"fields": ["order_result", "line_id"], "actor": auth.owner},
        actor=auth.owner,
    )
    cancel_runs(db, service)
    service.agent_state = {**service.agent_state, "action_card": None}
    return finish(db, service, auth, key, fingerprint, "order_access_revoked", "已撤回订单查询授权")


@router.post("/services/{ref}/verify-purchase")
def verify_purchase(ref: str, body: PurchaseVerification, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth, buyer=False)
    if previous:
        return detail_dto(db, service, auth)
    proof = db.get(Attachment, body.proof_id)
    if not proof or proof.session_id != service.id or not known_product(body.product):
        raise HTTPException(422, "凭证或产品无效")
    try:
        purchased = date.fromisoformat(body.purchase_date)
        expiry = date.fromisoformat(body.warranty_end_date) if body.warranty_end_date else None
        if purchased > now().date() or (expiry and expiry < purchased):
            raise ValueError()
    except ValueError:
        raise HTTPException(422, "购买和保修日期需要有效的 ISO 日期") from None
    policy_source = db.get(Document, body.policy_source_id) if body.policy_source_id else None
    if expiry and (
        not policy_source
        or not policy_source.sha256
        or policy_source.visibility != "public"
        or body.product not in policy_source.product_numbers
    ):
        raise HTTPException(422, "保修截止日期必须绑定核验过的产品政策来源")
    directory_status = dealer_status(db, body.country, body.seller_name)
    channel_status = (
        directory_status if body.dealer_authorization == "directory" else body.dealer_authorization
    )
    payload = {
        "product": body.product,
        "country": body.country.upper(),
        "seller": body.seller_name,
        "dealer_status": channel_status,
        "directory_status": directory_status,
        "authorization_source": (
            "dealer_directory" if body.dealer_authorization == "directory" else "staff_verified"
        ),
        "purchase_date": body.purchase_date,
        "warranty_end_date": body.warranty_end_date,
        "policy_source_id": body.policy_source_id,
        "policy_sha256": policy_source.sha256 if policy_source else None,
        "verification_note": body.verification_note,
    }
    invalidate_product(db, service, body.product, proof.id)
    service.agent_state = {
        **service.agent_state,
        "purchase_channel": (
            "authorized_dealer" if channel_status == "authorized" else "unverified"
        ),
    }
    put_fact(db, service, "purchase_proof", proof.id, proof.id, kind="staff_verified")
    put_fact(db, service, "verified_purchase", payload, proof.id, kind="staff_verified")
    complete_purchase_review(
        db, service, auth, proof_id=proof.id, status="approved", note=body.verification_note
    )
    return finish(
        db, service, auth, key, fingerprint, "purchase_verified", "已分别核验渠道与购买日期"
    )


@router.post("/services/{ref}/purchase-review")
def review_purchase_proof(
    ref: str,
    body: PurchaseReviewDecision,
    request: Request,
    db: DB,
    auth: Auth,
):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth, buyer=False)
    if previous:
        return detail_dto(db, service, auth)
    review = dict(service.agent_state.get("purchase_review") or {})
    if review.get("status") != "pending":
        raise HTTPException(409, "该凭证当前不在待审核队列")
    if review.get("proof_id") and review["proof_id"] != body.proof_id:
        raise HTTPException(409, "待审核凭证已变化，请刷新后重试")
    proof = db.get(Attachment, body.proof_id)
    if not proof or proof.session_id != service.id:
        raise HTTPException(404, "待审核凭证不存在")
    status = "rejected" if body.action == "reject" else "needs_more"
    put_fact(
        db,
        service,
        "purchase_proof",
        None,
        proof.id,
        kind="staff_verified",
        status="conflict" if body.action == "reject" else "missing",
        confidence_bps=0,
        confidence_method=f"staff_purchase_review_{status}.v1",
    )
    complete_purchase_review(
        db,
        service,
        auth,
        proof_id=proof.id,
        status=status,
        note=body.note,
    )
    prompt = (
        f"购买凭证未通过核验：{body.note}。请重新上传清晰、完整且与订单信息一致的凭证。"
        if body.action == "reject"
        else f"购买凭证还需要补充：{body.note}。请上传所需材料后继续。"
    )
    message(db, service, "system", prompt)
    service.status = "waiting_user"
    service.next_action = "重新上传或补充购买凭证"
    service.agent_state = {
        **service.agent_state,
        "action_card": {
            "id": secrets.token_hex(8),
            "kind": "field",
            "field": "purchase_proof",
            "question": prompt,
            "options": [],
        },
    }
    return finish(
        db,
        service,
        auth,
        key,
        fingerprint,
        "purchase_review_material_requested",
        "已完成后台凭证审核并请求买家补充材料",
    )


@router.post("/services/{ref}/confirmation-challenge", response_model=ChallengeView)
def challenge(ref: str, body: ConfirmationChallenge, response: Response, db: DB, auth: Auth):
    service = get_service(db, ref, auth, lock=True)
    owner_only(service, auth)
    check_version(service, body.expected_version)
    item = db.get(CaseProposal, body.proposal_id)
    if not item or item.session_id != service.id:
        raise HTTPException(404, "方案不存在")
    if (
        service.handoff
        or item.invalidated
        or item.consumed
        or item.expires <= now()
        or item.evidence_version != service.evidence_version
        or item.sha256 != body.proposal_hash
        or sha(item.snapshot) != item.sha256
        or item.approval_status not in {"not_required", "approved"}
    ):
        raise HTTPException(409, "方案已变化，请重新核验")
    token = secrets.token_urlsafe(32)
    item.token_hash = hashlib.sha256(token.encode()).hexdigest()
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires": item.expires.isoformat()}


@router.post("/services/{ref}/confirm-case")
def confirm(ref: str, body: CaseConfirmation, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    commit_proposal(db, service, auth, body)
    service.agent_state = {**service.agent_state, "action_card": None}
    return finish(
        db, service, auth, key, fingerprint, "case_recorded", "信息已登记，等待工作人员审核办理"
    )


@router.post("/services/{ref}/satisfaction")
def satisfaction(ref: str, body: SatisfactionInput, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth)
    if previous:
        return detail_dto(db, service, auth)
    invitation = service.agent_state.get("satisfaction_invitation")
    if (
        not isinstance(invitation, dict)
        or invitation.get("status") != "pending"
        or invitation.get("id") != body.invitation_id
    ):
        raise HTTPException(409, "满意度邀请无效或已使用")
    if not closure_allowed(db, service):
        raise HTTPException(409, "仍有未完成任务、业务单或人工处理，暂不能评价")
    if service.summary.get("rating") is not None:
        raise HTTPException(409, "本次服务已评价")
    service.summary = {**service.summary, "rating": body.score, "nps": body.nps_score}
    service.conversation_status = "closed"
    service.status = "closed"
    service.next_action = "服务已结束，记录可随时查询"
    service.agent_state = {
        **service.agent_state,
        "satisfaction_invitation": {
            **invitation,
            "status": "completed",
            "completed_at": now().isoformat(),
        },
        "action_card": None,
        "response": None,
    }
    result = finish(
        db,
        service,
        auth,
        key,
        fingerprint,
        "satisfaction_recorded",
        f"感谢您的评分！您的 {'好评' if body.score >= 4 else '反馈'} 帮助我们持续改进。",
    )
    # 服务权威结束点：若 agent 曾因检索知识失败转人工，结束后自动沉淀工单
    trigger_deposit_after_close(service.id)
    return result


def _deposit_replay(service) -> dict:
    snapshot = ticket_deposit_status(service.id)
    if snapshot:
        return snapshot
    return {"status": "replayed", "service_ref": service.service_ref}


def _deposit_guard(db, auth, ref):
    """工单沉淀共用前置：staff 鉴权 + 无行锁服务定位。

    不走 begin()：begin 会持有 service 行锁直到请求事务提交，而沉淀子图
    在独立 SessionLocal 事务中更新同一行 agent_state，会造成互等死锁。
    """
    seller(auth, db)
    service = get_service(db, ref, auth, lock=False)
    return service


@router.post("/services/{ref}/ticket-deposit/run", response_model=TicketDepositView)
async def ticket_deposit_run(
    ref: str,
    request: Request,
    db: DB,
    auth: Auth,
    body: TicketDepositInput | None = None,
):
    service = _deposit_guard(db, auth, ref)
    supplements = (body.supplements if body else {}) or {}
    key, fingerprint, previous = command(db, auth, request, {"supplements": supplements})
    if previous:
        return _deposit_replay(service)
    payload = await run_ticket_deposit(service.id, auth.user_id, supplements=supplements)
    record_command(db, key, fingerprint, service)
    db.commit()
    return payload


@router.post("/services/{ref}/ticket-deposit/revoke", response_model=TicketDepositView)
async def ticket_deposit_revoke(ref: str, request: Request, db: DB, auth: Auth):
    service = _deposit_guard(db, auth, ref)
    snapshot = ticket_deposit_status(service.id)
    if not snapshot:
        raise HTTPException(404, "当前服务没有工单沉淀记录")
    if snapshot.get("status") not in {"deposited", "partial"}:
        raise HTTPException(409, "工单未处于已沉淀状态，无需回滚")
    key, fingerprint, previous = command(db, auth, request, {})
    if previous:
        return _deposit_replay(service)
    payload = await revoke_ticket_deposit(service.id, auth.user_id)
    if not payload:
        raise HTTPException(409, "候选知识尚未发布，无需回滚")
    record_command(db, key, fingerprint, service)
    db.commit()
    return {**payload, "status": "revoked", "service_ref": service.service_ref}


@router.get("/services/{ref}/ticket-deposit", response_model=TicketDepositView)
def ticket_deposit_view(ref: str, db: DB, auth: Auth):
    seller(auth, db)
    service = get_service(db, ref, auth, lock=False)
    snapshot = ticket_deposit_status(service.id)
    if not snapshot:
        return {"status": "none", "service_ref": service.service_ref}
    return snapshot


@router.post("/services/{ref}/cancel-run")
@router.post("/services/{ref}/retry-run")
@router.post("/services/{ref}/resume-ai")
def control(ref: str, body: RunControl, request: Request, db: DB, auth: Auth):
    operation = request.url.path.rsplit("/", 1)[-1]
    service, key, fingerprint, previous = begin(
        ref, body, request, db, auth, buyer=operation != "resume-ai"
    )
    if previous:
        return detail_dto(db, service, auth)
    job = db.get(Job, body.run_id)
    if not job or job.session_id != service.id:
        raise HTTPException(404, "运行不存在")
    if job.run_version != body.expected_run_version:
        raise HTTPException(409, "运行已更新")
    if operation == "cancel-run":
        if job.state not in {"pending", "running"}:
            raise HTTPException(409, "当前运行已结束")
        cancel_runs(db, service, state="cancelled")
        service.next_action = "本轮处理已停止，信息仍保留"
        service.agent_state = {**service.agent_state, "action_card": None}
    elif operation == "retry-run":
        if service.handoff or job.state not in {"failed", "cancelled"}:
            raise HTTPException(409, "当前状态无法重试")
        latest = db.scalar(
            select(Job.id)
            .where(Job.session_id == service.id)
            .order_by(Job.created_at.desc())
            .limit(1)
        )
        if latest != job.id:
            raise HTTPException(409, "请重试最新一轮处理")
        job.state = "pending"
        job.controller_epoch = service.controller_epoch
        job.public_stage = "accepted"
    else:
        require_controller(service, auth)
        service.handoff = False
        service.handoff_status = "released"
        service.assignee = None
        service.lease_until = None
        service.controller_epoch += 1
        # A new domain resume event creates a new logical input, never sends an old draft.
        msg = message(db, service, "buyer", "继续当前服务")
        enqueue(db, service, msg)
    return finish(
        db, service, auth, key, fingerprint, operation.replace("-", "_"), service.next_action
    )


def replay_state_ref(value):
    if not isinstance(value, dict):
        return {}
    graph_state = value.get("graph_state")
    if not isinstance(graph_state, dict):
        return {
            "schema_version": value.get("schema_version", "legacy-node-state.v1"),
            "fields": sorted(value),
        }
    understanding = graph_state.get("understanding") or {}
    normalized = graph_state.get("normalized_request") or {}
    product_context = normalized.get("product_context") or {}
    response = graph_state.get("response") or {}
    recorded_hash = value.get("graph_state_sha256")
    return {
        "schema_version": value.get("schema_version"),
        "node": value.get("node"),
        "input_version": value.get("input_version"),
        "recorded_at": value.get("at"),
        "graph_state_sha256": recorded_hash,
        "snapshot_verified": bool(recorded_hash and recorded_hash == sha(graph_state)),
        "fields": sorted(graph_state),
        "understanding": {
            "dialogue_act": understanding.get("dialogue_act"),
            "intents": [
                {
                    "intent": item.get("intent"),
                    "action": item.get("action"),
                    "score_kind": item.get("score_kind"),
                }
                for item in understanding.get("intents", [])
            ],
            "product_candidate": understanding.get("product_candidate"),
            "safety": understanding.get("safety", False),
            "human_requested": understanding.get("human_requested", False),
            "locale": understanding.get("locale"),
        },
        "normalized_request": {
            "schema_version": normalized.get("schema_version"),
            "input_hash": normalized.get("input_hash"),
            "rules_version": normalized.get("rules_version"),
            "product_id": product_context.get("product_id"),
            "pn": product_context.get("pn"),
            "intent_count": len(normalized.get("intents", [])),
            "clarification_fields": normalized.get("clarification_fields", []),
            "objective_sha256": sha(normalized.get("objective", ""))
            if normalized.get("objective")
            else None,
        },
        "delegation_count": len(graph_state.get("delegation_refs", [])),
        "result_count": len(graph_state.get("result_refs", [])),
        "response": {
            "response_type": response.get("response_type"),
            "next_action": response.get("next_action"),
            "public_stage": response.get("public_stage"),
            "evidence_count": len(response.get("evidence_refs", [])),
            "content_sha256": sha(response.get("content", "")) if response.get("content") else None,
        },
    }


@router.get("/services/{ref}/runs/{run_id}/archive")
def archive(ref: str, run_id: str, db: DB, auth: Auth):
    seller(auth, db)
    service = get_service(db, ref, auth)
    job = db.get(Job, run_id)
    if not job or job.session_id != service.id:
        raise HTTPException(404)
    attempts = list(
        db.scalars(
            select(RunAttempt).where(RunAttempt.run_id == run_id).order_by(RunAttempt.version)
        )
    )
    attempt_ids = [attempt.id for attempt in attempts]
    nodes = list(
        db.scalars(
            select(NodeExecution)
            .where(NodeExecution.attempt_id.in_(attempt_ids))
            .order_by(NodeExecution.attempt_id, NodeExecution.sequence)
        )
    )
    tool_runs = list(
        db.scalars(
            select(ToolRun)
            .where(ToolRun.session_id == service.id)
            .where(
                (ToolRun.attempt_id.in_(attempt_ids))
                | ((ToolRun.attempt_id.is_(None)) & (ToolRun.case_id.is_not(None)))
            )
            .order_by(ToolRun.started_at)
        )
    )
    rules = list(
        db.scalars(
            select(RuleRun).where(RuleRun.session_id == service.id).order_by(RuleRun.created_at)
        )
    )
    gates = list(
        db.scalars(
            select(GateDecision)
            .where(GateDecision.session_id == service.id)
            .order_by(GateDecision.created_at)
        )
    )
    audit = list(
        db.scalars(
            select(DecisionEvent)
            .where(DecisionEvent.session_id == service.id)
            .order_by(DecisionEvent.id)
        )
    )
    return {
        "service_ref": service.service_ref,
        "service_title": service.title,
        "run_id": run_id,
        "mode": "verified_recorded_replay",
        "read_only": True,
        "replay_contract": {
            "schema_version": "recorded-replay.v1",
            "execution_allowed": False,
            "source": "persisted_node_snapshots",
            "snapshot_count": len(nodes),
        },
        "attempts": [a.manifest for a in attempts if a.manifest],
        "nodes": [
            {
                "attempt_id": node.attempt_id,
                "sequence": node.sequence,
                "node": node.node,
                "stage": node.stage,
                "status": node.status,
                "state_ref": replay_state_ref(node.state_ref),
                "state_sha256": node.state_sha256,
                "error_code": node.error_code,
                "started_at": node.started_at,
                "finished_at": node.finished_at,
            }
            for node in nodes
        ],
        "tool_runs": [
            {
                "id": run.id,
                "attempt_id": run.attempt_id,
                "delegation_id": run.delegation_id,
                "tool_id": run.tool_id,
                "status": run.status,
                "input_hash": run.input_hash,
                "input_summary": run.input_summary,
                "output_hash": run.output_hash,
                "output_payload": run.output_payload,
                "error_code": run.error_code,
                "attempts": run.attempts,
                "duration_ms": run.duration_ms,
            }
            for run in tool_runs
        ],
        "rule_runs": [
            {
                "id": run.id,
                "task_id": run.task_id,
                "rule_package_id": run.rule_package_id,
                "policy_version": run.policy_version,
                "input_hash": run.input_hash,
                "output": run.output,
                "output_hash": run.output_hash,
            }
            for run in rules
        ],
        "gate_decisions": [
            {
                "id": gate.id,
                "task_id": gate.task_id,
                "risk": gate.risk,
                "score_bps": gate.score_bps,
                "threshold_bps": gate.threshold_bps,
                "decision": gate.decision,
                "reason_codes": gate.reason_codes,
                "evidence_refs": gate.evidence_refs,
                "calibration_version": gate.calibration_version,
            }
            for gate in gates
        ],
        "audit_chain": {
            "events": len(audit),
            "head": audit[-1].event_hash if audit else None,
            "verified": verify_chain(audit),
        },
    }


@router.get("/staff/runs/{run_id}/archive")
def staff_archive(run_id: str, db: DB, auth: Auth):
    seller(auth, db)
    job = db.get(Job, run_id)
    if not job:
        raise HTTPException(404, "运行记录不存在")
    service = db.get(Service, job.session_id)
    if not service:
        raise HTTPException(404, "关联服务不存在")
    return archive(service.service_ref, run_id, db, auth)


@router.post("/services/{ref}/case-review")
def case_review(ref: str, body: CaseReview, request: Request, db: DB, auth: Auth):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth, buyer=False)
    if previous:
        return detail_dto(db, service, auth)
    case = db.get(ServiceCase, body.case_id)
    if not case or case.session_id != service.id:
        raise HTTPException(404, "登记单不存在")
    if case.version != body.case_version or case.status in TERMINAL:
        raise HTTPException(409, "登记单已更新")
    if body.action == "claim":
        if case.reviewer and case.reviewer != auth.user_id:
            raise HTTPException(409, "办理任务已由其他工作人员领取")
        case.reviewer = auth.user_id
        if case.integration_mode != "sandbox":
            case.status = "human_reviewing"
    else:
        if case.reviewer != auth.user_id:
            raise HTTPException(409, "请先领取办理任务")
        if body.action == "release":
            case.reviewer = None
            case.status = (
                case.result.get("provider_status", "accepted")
                if case.integration_mode == "sandbox"
                else "recorded"
            )
        elif body.action == "reject":
            case.status = "rejected"
            task = db.get(Task, case.task_id)
            task.status = "rejected"
            task.resolution = body.note
            task.version += 1
        else:
            case.status = "manual_review"
    case.result = {
        **case.result,
        "last_action": body.action,
        "note": body.note,
        "actor": auth.user_id,
        "at": now().isoformat(),
    }
    case.version += 1
    return finish(db, service, auth, key, fingerprint, "case_review", "工作人员已更新办理审核结果")


@router.post("/services/{ref}/cases/{case_id}/sandbox-transition")
def transition_sandbox_case(
    ref: str,
    case_id: str,
    body: SandboxCaseTransition,
    request: Request,
    db: DB,
    auth: Auth,
):
    service, key, fingerprint, previous = begin(ref, body, request, db, auth, buyer=False)
    if previous:
        return detail_dto(db, service, auth)
    case = db.get(ServiceCase, case_id)
    if (
        not case
        or case.id != body.case_id
        or case.session_id != service.id
        or case.version != body.case_version
    ):
        raise HTTPException(409, "赛事沙箱办理单已更新")
    if case.integration_mode != "sandbox":
        raise HTTPException(409, "当前办理单不是赛事沙箱模式")
    if case.reviewer != auth.user_id:
        raise HTTPException(409, "请先领取办理任务")
    transitions = {
        ("accepted", "start_fulfillment"): "in_progress",
        ("in_progress", "complete"): "completed",
        ("accepted", "reject"): "rejected",
        ("in_progress", "reject"): "rejected",
    }
    target = transitions.get((case.status, body.transition))
    if not target:
        raise HTTPException(409, "赛事沙箱状态转换不合法")
    timestamp = now()
    event_id = (
        "sandbox-event-"
        + sha(
            [
                case.id,
                case.version,
                case.status,
                target,
                body.note,
                get_settings().case_sandbox_manifest_version,
            ]
        )[:24]
    )
    operation = db.scalar(select(CaseOperation).where(CaseOperation.case_id == case.id))
    if not operation:
        raise HTTPException(409, "赛事沙箱缺少持久化操作记录")
    transition_event = {
        "provider_event_id": event_id,
        "event_type": body.transition,
        "from_status": case.status,
        "status": target,
        "note": body.note,
        "actor": auth.user_id,
        "verified_at": timestamp.isoformat(),
        "sandbox_manifest_version": get_settings().case_sandbox_manifest_version,
    }
    history = list(operation.confirmation.get("events", []))
    operation.status = "running" if target == "in_progress" else "succeeded"
    operation.confirmation = {
        **operation.confirmation,
        "events": [*history, transition_event],
    }
    case.status = target
    case.result = {
        **case.result,
        "provider_status": target,
        "provider_event_id": event_id,
        "verified_at": timestamp.isoformat(),
        "fulfillment_ref": f"FUL-{case.case_ref}",
        "sandbox_manifest_version": get_settings().case_sandbox_manifest_version,
        "note": body.note,
    }
    case.version += 1
    task = db.get(Task, case.task_id)
    if target == "completed":
        task.status = "completed"
        task.state = {**task.state, "phase": "completed"}
        task.resolution = "赛事沙箱完成事件已核验"
        service.handoff = False
        service.handoff_status = "released"
        service.status = "in_progress"
        service.conversation_status = "open"
        service.next_action = "换货赛事沙箱已完成，可查看办理回执"
        service.automation_outcome = "case_submitted"
    elif target == "rejected":
        task.status = "rejected"
        task.state = {**task.state, "phase": "rejected"}
        task.resolution = "赛事沙箱已拒绝办理"
        service.handoff = False
        service.handoff_status = "released"
        service.status = "in_progress"
        service.conversation_status = "open"
        service.next_action = "赛事沙箱已返回拒绝结果，可请求工作人员复核"
        service.automation_outcome = "case_submitted"
    else:
        task.status = "in_progress"
        task.state = {**task.state, "phase": "waiting_external"}
        service.status = "waiting_external"
        service.conversation_status = "waiting_external"
        service.next_action = "换货赛事沙箱正在履约"
        service.automation_outcome = "case_submitted"
    task.version += 1
    append_decision_event(
        db,
        service.id,
        "sandbox_case_transition",
        {
            "case_id": case.id,
            "case_ref": case.case_ref,
            "provider_event_id": event_id,
            "from_status": transition_event["from_status"],
            "status": target,
            "sandbox_manifest_version": get_settings().case_sandbox_manifest_version,
        },
        actor=auth.user_id,
    )
    return finish(
        db,
        service,
        auth,
        key,
        fingerprint,
        "sandbox_case_transition",
        "赛事沙箱办理状态已核验",
    )


async def execute_external_case(
    ref,
    case_id,
    body,
    request,
    db,
    auth,
    tool_id,
):
    seller(auth, db)
    key, fingerprint, previous = command(db, auth, request, body.model_dump())
    service = get_service(db, ref, auth, lock=True)
    if previous:
        return detail_dto(db, service, auth)
    check_version(service, body.expected_version)
    case = db.get(ServiceCase, case_id)
    if (
        not case
        or case.id != body.case_id
        or case.session_id != service.id
        or case.version != body.case_version
    ):
        raise HTTPException(409, "登记单已更新")
    if case.reviewer != auth.user_id:
        raise HTTPException(409, "请先领取办理任务")
    if tool_id == "submit_case" and (
        case.integration_mode != "assisted"
        or case.status not in {"human_reviewing", "manual_review"}
    ):
        raise HTTPException(409, "当前登记单不能重复提交外部办理")
    if tool_id == "sync_case" and (
        case.integration_mode != "external" or case.status not in {"accepted", "in_progress"}
    ):
        raise HTTPException(409, "当前登记单没有可同步的外部办理状态")
    outbox = enqueue_case_event(db, service, case, tool_id, auth.user_id)
    event(
        db,
        service,
        auth.owner,
        f"external_case_{tool_id}_queued",
        "外部办理请求已可靠登记",
        payload={"case_id": case.id, "outbox_event_id": outbox.id},
    )
    record_command(db, key, fingerprint, service)
    db.commit()
    await deliver_outbox_event(outbox.id)
    db.expire_all()
    service = get_service(db, ref, auth)
    return detail_dto(db, service, auth)


@router.post("/services/{ref}/cases/{case_id}/submit")
async def submit_external_case(
    ref: str,
    case_id: str,
    body: ExternalCaseSubmit,
    request: Request,
    db: DB,
    auth: Auth,
):
    return await execute_external_case(
        ref,
        case_id,
        body,
        request,
        db,
        auth,
        "submit_case",
    )


@router.post("/services/{ref}/cases/{case_id}/sync")
async def sync_external_case(
    ref: str,
    case_id: str,
    body: ExternalCaseSync,
    request: Request,
    db: DB,
    auth: Auth,
):
    return await execute_external_case(
        ref,
        case_id,
        body,
        request,
        db,
        auth,
        "sync_case",
    )


@router.post("/integrations/cases/webhook")
async def external_case_webhook(
    request: Request,
    db: DB,
    x_webhook_timestamp: str = Header(alias="X-Webhook-Timestamp"),
    x_webhook_signature: str = Header(alias="X-Webhook-Signature"),
    x_webhook_event_id: str = Header(default="", alias="X-Webhook-Event-ID"),
):
    settings = get_settings()
    raw = await request.body()
    timestamp = x_webhook_timestamp
    signature = x_webhook_signature
    event_id = x_webhook_event_id
    try:
        observed_at = int(timestamp)
    except ValueError:
        observed_at = 0
    if (
        not valid_signature(settings.case_webhook_secret, timestamp, raw, signature)
        or abs(int(now().timestamp()) - observed_at) > settings.case_webhook_tolerance_seconds
    ):
        raise HTTPException(401, "外部办理回调验签失败")
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "外部办理回调不是有效 JSON") from exc
    payload_event_id = str(payload.get("provider_event_id") or "")
    if event_id and payload_event_id and event_id != payload_event_id:
        raise HTTPException(422, "外部办理回调事件编号不一致")
    event_id = event_id or payload_event_id
    if not event_id:
        raise HTTPException(422, "外部办理回调缺少事件编号")
    try:
        receipt, created = accept_inbox(
            db,
            provider="case_api",
            event_id=event_id,
            raw=raw,
            payload=payload,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if created:
        try:
            process_inbox(db, receipt)
        except ValueError as exc:
            receipt.status = "rejected"
            receipt.error = "INVALID_PROVIDER_STATE"
            receipt.processed_at = now()
            db.commit()
            raise HTTPException(422, "外部办理回调状态无效") from exc
        db.commit()
    return {"event_id": event_id, "status": receipt.status, "duplicate": not created}


@router.post("/staff/sops")
def publish_sop(body: SOPPublish, db: DB, auth: Auth):
    seller(auth, db)
    if not known_product(body.product):
        raise HTTPException(422, "产品型号不在当前支持范围")
    sources = [db.get(Document, source_id) for source_id in body.source_ids]
    if any(
        not d
        or not d.sha256
        or d.visibility != "public"
        or (d.product_numbers and body.product not in d.product_numbers)
        for d in sources
    ):
        raise HTTPException(422, "来源缺失、不可见或产品不匹配")
    if any(step.source_id not in body.source_ids for step in body.steps):
        raise HTTPException(422, "每个步骤必须引用本次核验的来源")
    if body.effective_to and body.effective_to <= body.effective_from:
        raise HTTPException(422, "SOP 失效时间必须晚于生效时间")
    for index, step in enumerate(body.steps):
        for target in step.next_by_result.values():
            if isinstance(target, int) and not (index < target < len(body.steps)):
                raise HTTPException(422, "SOP 结果分支只能前进到后续有效步骤")
    item = SOP(
        product=body.product,
        title=body.title,
        symptoms=body.symptoms,
        steps=[s.model_dump(mode="json") for s in body.steps],
        source_ids=body.source_ids,
        source_hashes={d.id: d.sha256 for d in sources},
        countries=[country.upper() for country in body.countries],
        channels=body.channels,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        state="draft",
        published_by=auth.user_id,
    )
    db.add(item)
    db.commit()
    return {"id": item.id, "version": item.version, "state": item.state}


@router.post("/staff/sops/{sop_id}/review")
def review_sop(sop_id: str, body: GovernanceReview, db: DB, auth: Auth):
    seller(auth, db)
    item = db.get(SOP, sop_id)
    if not item:
        raise HTTPException(404, "SOP 不存在")
    if item.version != body.expected_version or item.state != "draft":
        raise HTTPException(409, "SOP 已更新或不在待审核状态")
    if item.published_by == auth.user_id:
        raise HTTPException(409, "SOP 创建人与审核人必须不同")
    item.reviewed_by = auth.user_id
    item.state = "published" if body.decision == "approve" else "rejected"
    item.published_at = now() if body.decision == "approve" else None
    item.version += 1
    if body.decision == "approve":
        db.flush()
        build_and_activate_manifest(
            db,
            actor=auth.user_id,
            reason=f"sop:publish:{item.id}:v{item.version}",
        )
    db.commit()
    return {"id": item.id, "version": item.version, "state": item.state}


@router.get("/staff/sops")
def list_sops(db: DB, auth: Auth):
    seller(auth, db)
    return [
        {
            "id": s.id,
            "product": s.product,
            "title": s.title,
            "version": s.version,
            "steps": s.steps,
            "source_ids": s.source_ids,
            "state": s.state,
            "countries": s.countries,
            "channels": s.channels,
            "effective_from": s.effective_from,
            "effective_to": s.effective_to,
            "created_by": s.published_by,
            "reviewed_by": s.reviewed_by,
        }
        for s in db.scalars(select(SOP))
    ]


@router.post("/staff/rule-packages")
def create_rule_package(body: RulePackageCreate, db: DB, auth: Auth):
    seller(auth, db)
    if body.effective_to and body.effective_to <= body.effective_from:
        raise HTTPException(422, "规则失效时间必须晚于生效时间")
    if any(not known_product(product) for product in body.products):
        raise HTTPException(422, "规则包含不受支持的产品型号")
    payload = body.model_dump(mode="json")
    item = RulePackage(
        name=body.name,
        version=body.version,
        products=body.products,
        countries=[country.upper() for country in body.countries],
        channels=body.channels,
        rules=payload["rules"],
        sha256=sha(payload),
        state="draft",
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        created_by=auth.user_id,
    )
    db.add(item)
    db.commit()
    return {
        "id": item.id,
        "name": item.name,
        "version": item.version,
        "sha256": item.sha256,
        "state": item.state,
    }


@router.post("/staff/rule-packages/{package_id}/review")
def review_rule_package(
    package_id: str,
    body: GovernanceReview,
    db: DB,
    auth: Auth,
):
    seller(auth, db)
    item = db.get(RulePackage, package_id)
    if not item:
        raise HTTPException(404, "规则包不存在")
    if item.state != "draft" or body.expected_version != 1:
        raise HTTPException(409, "规则包已更新或不在待审核状态")
    if item.created_by == auth.user_id:
        raise HTTPException(409, "规则包创建人与审核人必须不同")
    item.reviewed_by = auth.user_id
    item.state = "published" if body.decision == "approve" else "rejected"
    item.published_at = now() if body.decision == "approve" else None
    db.commit()
    return {
        "id": item.id,
        "name": item.name,
        "version": item.version,
        "sha256": item.sha256,
        "state": item.state,
    }


@router.get("/staff/rule-packages")
def list_rule_packages(db: DB, auth: Auth):
    seller(auth, db)
    return [
        {
            "id": item.id,
            "name": item.name,
            "version": item.version,
            "sha256": item.sha256,
            "state": item.state,
            "products": item.products,
            "countries": item.countries,
            "channels": item.channels,
            "effective_from": item.effective_from,
            "effective_to": item.effective_to,
            "created_by": item.created_by,
            "reviewed_by": item.reviewed_by,
        }
        for item in db.scalars(select(RulePackage).order_by(RulePackage.name, RulePackage.version))
    ]
