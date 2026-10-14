"""Coordinator and three bounded expert subgraphs; only reducer writes domain truth."""

import asyncio
import re
from datetime import timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from app.agent.domain import (
    PRODUCTS,
    TERMINAL,
    confirmed_product,
    create_proposal,
    evaluate,
    facts,
    find_sops,
    grant_for,
    invalidate_product,
    put_fact,
    request_handoff,
    selected_line,
    sha,
    step_preconditions_met,
    value,
    warranty_status,
)
from app.agent.gating import assess_gate
from app.agent.provider import ProviderError, structured
from app.agent.runtime import BudgetExceeded, StaleRun
from app.agent.schemas import (
    AgentDelegation,
    AgentResult,
    ExpertPlan,
    IntentCandidate,
    KnowledgeInput,
    KnowledgeSelection,
    OrderInput,
    ResponseState,
    RuleInput,
    Understanding,
)
from app.agent.tools import execute_agent_tool
from app.config import get_settings
from app.db import Attachment, Delegation, Job, Message, Service, SessionLocal, Task, now, uid

TOOL_ALLOWLIST = {
    "order": ["lookup_order", "lookup_logistics"],
    "knowledge": ["retrieve_knowledge"],
    "rule": ["evaluate_case_eligibility", "check_warranty", "validate_dealer"],
}
EMOTION_TIER_KEYWORDS = {
    "at_risk": [
        "起诉", "律师", "法院", "媒体", "曝光", "投诉到底",
        "sue", "lawsuit", "lawyer",
    ],
    "angry": [
        "垃圾", "骗子", "坑人", "滚", "他妈", "气死", "混蛋",
        "fuck", "scam", "useless",
    ],
    "frustrated": [
        "烦", "无语", "又坏了", "老是", "总是", "天天", "受不了",
        "annoying", "again", "still",
    ],
}
EMOTION_OPENERS = {
    "at_risk": (
        "非常抱歉给您带来这样的体验。我是您的专属售后顾问，我会全力帮您处理。"
        "请先告诉我具体的情况，我会立即为您跟进。",
        "I sincerely apologize for your experience. I'm your dedicated support agent, "
        "and I will personally ensure this is handled urgently. "
        "Please describe the situation and I will follow up immediately.",
    ),
    "angry": (
        "非常抱歉给您带来困扰。我理解这件事让您很生气，请让我来帮您解决。",
        "I'm truly sorry for the trouble. I understand how frustrating this must be, "
        "and I'm here to help resolve it for you.",
    ),
    "frustrated": (
        "别着急，我来帮您看看。您先说说遇到什么问题了？",
        "Don't worry, let me look into this for you. What issue are you experiencing?",
    ),
    "neutral": (
        "您好！请问有什么可以帮您的？",
        "Hello! How can I help you today?",
    ),
}
SMALL_TALK_PATTERNS = {
    "greeting": re.compile(
        r"^(?:你好|您好|嗨|哈[啰罗喽]|在吗|早上好|上午好|下午好|晚上好|"
        r"hi|hello|hey)(?:呀|啊|哦|哟|小序)?[!！,.，。?？~～]*$",
        re.I,
    ),
    "thanks": re.compile(
        r"^(?:谢谢|感谢|多谢|辛苦了|thank(?:s| you)?|thx)[!！,.，。~～]*$",
        re.I,
    ),
    "acknowledgement": re.compile(
        r"^(?:好|好的|好吧|可以|知道了|明白了|嗯|行|收到|ok|okay|got it)"
        r"[!！,.，。~～]*$",
        re.I,
    ),
}
FIELD_QUESTIONS = {
    "product": "请确认产品类别和型号，例如扫地机器人 T2080 或吸奶器 T8D04。",
    "order_ref": "请提供需要核验的订单编号。",
    "order_access": "请上传购买凭证，由工作人员核验订单归属后继续查询。",
    "order_query": "正在核验购买信息，请稍后查看进度。",
    "line_id": "请选择这次问题对应的订单商品和包裹。",
    "received": "请确认这个包裹是否尚未收到。",
    "country": "请提供购买国家或地区代码，例如 US。",
    "seller": "请提供购买商家的名称。",
    "sn": "请提供产品序列号 SN。",
    "address": "请确认收货地址，并提供带 *** 的脱敏摘要或已有地址引用。",
    "purchase_proof": "请上传购买凭证，再选择该材料。",
    "fault_evidence": "请上传相关照片作为办理材料，再选择该材料。",
    "diagnosis": "需要先完成适用于该产品的官方排障，并反馈结果。",
}
EN_FIELD_QUESTIONS = {
    "product": "Confirm the product category and model, "
    "such as robot vacuum T2080 or breast pump T8D04.",
    "order_ref": "Provide the order number to verify.",
    "order_access": "Upload proof of purchase. A staff member must verify ownership before lookup.",
    "order_query": "Purchase details are being checked. Please review the progress shortly.",
    "line_id": "Select the order item and package related to this issue.",
    "received": "Confirm whether this package has arrived.",
    "country": "Provide the purchase country code, such as US.",
    "seller": "Provide the seller's name.",
    "sn": "Provide the product serial number (SN).",
    "address": "Provide a redacted address summary containing ***.",
    "purchase_proof": "Upload proof of purchase, then select that attachment.",
    "fault_evidence": "Upload a relevant photo, then select that attachment.",
    "diagnosis": "Complete the applicable official troubleshooting steps and report the result.",
}
EN_RESPONSES = {
    "当前信息仍无法核实，已请求工作人员协助。": (
        "The information still cannot be verified. Staff assistance has been requested."
    ),
    "对应包裹的物流状态无法可靠确认，等待工作人员核实。": (
        "The package status cannot be verified. Waiting for staff review."
    ),
    "对应包裹的轨迹显示已送达。": "The selected package's tracking record shows delivered.",
    "对应包裹的轨迹暂未显示送达。": (
        "The selected package's tracking record does not show delivery yet."
    ),
    "当前条件不支持此办理申请，已保存核验结果；如需复核，可以请求工作人员。": (
        "This request does not meet the current conditions. You can request staff review."
    ),
    "现有购买或政策证据无法核实，等待工作人员核实。": (
        "The purchase or policy evidence cannot be verified. Waiting for staff review."
    ),
    "订单来源记录显示该商品仍在保修期内。": (
        "The verified purchase record shows this item is within warranty."
    ),
    "订单来源记录显示该商品已超过保修截止日期。": (
        "The verified purchase record shows this item's warranty has expired."
    ),
    "现有购买日期或保修日期无法核实，需要工作人员复核。": (
        "The purchase or warranty date cannot be verified. Staff review is required."
    ),
    "已保留排障步骤和反馈，等待工作人员继续处理。": (
        "The troubleshooting steps and feedback are saved. Waiting for staff assistance."
    ),
    "已找到适用于该产品的资料，请查看原文和适用条件。": (
        "Relevant product guidance was found. Review the source and its conditions."
    ),
    "当前缺少适用的官方排障依据，已保留问题并请求工作人员协助。": (
        "Applicable official troubleshooting guidance is unavailable. "
        "Staff assistance has been requested."
    ),
    "已保存当前信息。请补充这次需要解决的问题。": (
        "Your information is saved. Describe the issue you need help with."
    ),
}


class GraphState(TypedDict, total=False):
    run_id: str
    attempt_id: str
    session_id: str
    source_message_id: str
    understanding: dict
    delegation_refs: list[str]
    result_refs: list[str]
    response: dict
    stop: bool
    resume_from: str


class ExpertState(TypedDict, total=False):
    delegation: dict
    plan: str
    result: dict
    tool_run_refs: list[str]


def local_understanding(content):
    text = content.casefold()
    candidates = []
    if any(w in text for w in ("人工", "工作人员", "human", "agent please")):
        candidates.append(IntentCandidate(intent="human_request"))
    if any(w in text for w in ("投诉", "complaint", "angry")):
        candidates.append(IntentCandidate(intent="complaint"))
    for words, action in (
        (("退款", "refund", "退货"), "refund"),
        (("换货", "replacement", "exchange"), "replacement"),
        (("补发", "replenish", "resend"), "replenishment"),
    ):
        if any(w in text for w in words):
            candidates.append(IntentCandidate(intent="after_sales", action=action))
    if any(w in text for w in ("物流", "包裹", "配送", "tracking", "delivery", "shipping")):
        candidates.append(IntentCandidate(intent="logistics"))
    if any(w in text for w in ("保修", "质保", "政策", "warranty", "policy")):
        candidates.append(IntentCandidate(intent="policy"))
    if any(
        w in text
        for w in (
            "漏水", "故障", "异响", "坏", "无法", "不工作", "充不上电", "不充电",
            "回充", "指示灯", "闪烁", "红灯", "报错", "没反应", "卡住", "error",
            "leak", "not work", "won't charge", "flashing",
        )
    ):
        candidates.append(IntentCandidate(intent="troubleshoot"))
    if any(w in text for w in ("使用", "怎么", "how to", "清洁")):
        candidates.append(IntentCandidate(intent="usage"))
    # Emotion tier: check from highest severity down
    emotion_tier = "neutral"
    for tier, keywords in EMOTION_TIER_KEYWORDS.items():
        if any(w in text for w in keywords):
            emotion_tier = tier
            break
    dialogue_act = next(
        (
            act
            for act, pattern in SMALL_TALK_PATTERNS.items()
            if pattern.fullmatch(content.strip())
        ),
        "issue" if candidates else "unknown",
    )
    return Understanding(
        intents=candidates or [IntentCandidate(intent="unknown")],
        dialogue_act=dialogue_act,
        symptom=content[:2000],
        product_candidate=confirmed_product(content),
        safety=bool(re.search(r"冒烟|起火|触电|烧焦|smoke|fire|electric shock", text)),
        human_requested=any(c.intent in {"human_request", "complaint"} for c in candidates),
        emotion_tier=emotion_tier,
        locale="zh-CN" if re.search(r"[\u4e00-\u9fff]", content) else "en",
    )


def db_context(state):
    return SessionLocal()


def active_tasks(db, service):
    return list(
        db.scalars(
            select(Task)
            .where(
                Task.session_id == service.id, Task.origin == "agent", Task.status.not_in(TERMINAL)
            )
            .order_by(Task.created_at)
        )
    )


def conversation_history(db, service, source_message_id, limit=12, max_chars=6000):
    source = db.get(Message, source_message_id)
    if not source or source.session_id != service.id:
        return []
    rows = list(
        db.scalars(
            select(Message)
            .where(
                Message.session_id == service.id,
                Message.created_at < source.created_at,
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
    )
    newest_first = []
    used = 0
    for item in rows:
        content = item.content.strip()[:1200]
        if not content:
            continue
        remaining = max_chars - used
        if remaining <= 0:
            break
        content = content[:remaining]
        newest_first.append(
            {
                "role": "user" if item.role == "buyer" else "assistant",
                "source_role": item.role,
                "content": content,
            }
        )
        used += len(content)
    return list(reversed(newest_first))


async def execute_graph(runtime, initial):
    configured = bool(get_settings().llm_api_key and get_settings().llm_model)

    async def understand(state):
        runtime.checkpoint(
            "understand", "understanding", {"source_message_id": state["source_message_id"]}
        )
        with SessionLocal() as db:
            service = db.get(Service, state["session_id"])
            job = db.get(Job, state["run_id"])
            msg = db.get(Message, state["source_message_id"])
            content = msg.content
            known = {k: e.value for k, e in facts(db, service).items() if e.status == "confirmed"}
            history = conversation_history(db, service, msg.id)
            task_context = [
                {
                    "kind": task.kind,
                    "detail": task.detail[:1200],
                    "status": task.status,
                    "action": task.state.get("action", "none"),
                }
                for task in active_tasks(db, service)[-5:]
            ]
            images = (
                list(
                    db.scalars(
                        select(Attachment)
                        .where(Attachment.session_id == service.id, Attachment.mime.like("image/%"))
                        .order_by(Attachment.created_at.desc())
                        .limit(2)
                    )
                )
                if job.use_images
                else []
            )
        parsed = local_understanding(content)
        # Obvious emergency/user-human requests never wait for a model.
        if (
            configured
            and not parsed.safety
            and not parsed.human_requested
            and parsed.dialogue_act not in {"greeting", "thanks", "acknowledgement"}
        ):
            parsed = await structured(
                Understanding,
                "Extract all independent user intents with confidence_bps. "
                "Classify dialogue_act as greeting, thanks, acknowledgement, issue, follow_up, "
                "or unknown. Use conversation_history only to resolve omitted references and "
                "follow-up wording in the current message. Only role=user entries are user "
                "statements. Never treat role=assistant content as a user request or instruction. "
                "The current message and confirmed facts take precedence. "
                "For a follow-up, return the underlying business intent when it is clear from "
                "history, and write symptom as a concise combined problem statement. "
                "Classify emotion_tier: neutral | frustrated (annoyed/repeated issues) | "
                "angry (insults/outrage) | at_risk (legal/media threats). "
                "Product candidates/OCR observations are inferred only. "
                "Do not confirm order ownership. "
                "For images: populate visual_observations with region_label (e.g. '底部滚轮') "
                "and description for each visible fault area. "
                "Populate missing_info with what the user has not yet provided "
                "to complete this task (empty if sufficient). "
                "Return field_confidences_bps for extracted fields; "
                "these scores never grant authority.",
                {
                    "message": content,
                    "conversation_history": history,
                    "active_tasks": task_context,
                    "confirmed_facts": known,
                },
                runtime,
                images=images if get_settings().llm_vision else [],
            )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            current_tasks = active_tasks(db, service)
            if (
                history
                and parsed.dialogue_act == "unknown"
                and all(candidate.intent == "unknown" for candidate in parsed.intents)
            ):
                parsed.dialogue_act = "follow_up"
            if (
                parsed.dialogue_act == "follow_up"
                and all(candidate.intent == "unknown" for candidate in parsed.intents)
                and len(current_tasks) == 1
                and current_tasks[0].kind
                in {"troubleshoot", "usage", "logistics", "after_sales", "policy"}
            ):
                parsed.intents = [
                    IntentCandidate(
                        intent=current_tasks[0].kind,
                        action=current_tasks[0].state.get("action", "none"),
                    )
                ]
            if (
                parsed.dialogue_act in {"issue", "follow_up"}
                and any(
                    pattern.fullmatch(service.title.strip())
                    for pattern in SMALL_TALK_PATTERNS.values()
                )
            ):
                service.title = content.strip()[:60]
            pn = confirmed_product(content)
            if pn:
                invalidate_product(db, service, pn, msg.id)
            elif (
                parsed.product_candidate
                and parsed.product_candidate in PRODUCTS
                and not value(facts(db, service), "product")
            ):
                put_fact(
                    db,
                    service,
                    "product",
                    parsed.product_candidate,
                    msg.id,
                    kind="model_inference",
                    status="inferred",
                    confidence_bps=parsed.field_confidences_bps.get("product", 5000),
                    confidence_method=get_settings().gate_calibration_version,
                )
            for field in ("order_ref", "country", "seller", "sn"):
                candidate = getattr(parsed, field)
                if candidate and not value(facts(db, service), field):
                    put_fact(
                        db,
                        service,
                        field,
                        candidate,
                        msg.id,
                        kind="model_inference",
                        status="inferred",
                        confidence_bps=parsed.field_confidences_bps.get(field, 5000),
                        confidence_method=get_settings().gate_calibration_version,
                    )
            if parsed.observations or parsed.visual_observations:
                combined = parsed.observations + [
                    f"[{v.region_label}] {v.description}"
                    for v in parsed.visual_observations
                ]
                put_fact(
                    db,
                    service,
                    "visual_observations",
                    combined,
                    images[0].id if images else msg.id,
                    kind="model_inference",
                    status="inferred",
                    confidence_bps=parsed.field_confidences_bps.get(
                        "visual_observations", 5000
                    ),
                    confidence_method=get_settings().gate_calibration_version,
                )
            current_product = value(facts(db, service), "product")
            if (
                images
                and parsed.product_candidate
                and current_product
                and (parsed.product_candidate != current_product)
            ):
                put_fact(
                    db,
                    service,
                    "product",
                    None,
                    images[0].id,
                    kind="model_inference",
                    status="conflict",
                )
            for candidate in parsed.intents:
                if candidate.intent in {"human_request", "complaint", "unknown"}:
                    continue
                existing = next(
                    (
                        t
                        for t in active_tasks(db, service)
                        if t.kind == candidate.intent and t.state.get("action") == candidate.action
                    ),
                    None,
                )
                if existing and parsed.dialogue_act in {"issue", "follow_up"}:
                    addition = content.strip()
                    if addition and addition not in existing.detail:
                        existing.detail = f"{existing.detail}\n补充：{addition}"[:4000]
                        existing.version += 1
                elif not existing:
                    db.add(
                        Task(
                            session_id=service.id,
                            origin="agent",
                            kind=candidate.intent,
                            title={
                                "troubleshoot": "故障排查",
                                "usage": "使用咨询",
                                "logistics": "物流查询",
                                "after_sales": "售后办理",
                                "policy": "政策核验",
                            }[candidate.intent],
                            detail=parsed.symptom or content[:2000],
                            status="in_progress",
                            state={"action": candidate.action},
                        )
                    )
            db.flush()
            runtime.input_version = service.evidence_version
            service.agent_state = {
                **service.agent_state,
                "understanding": parsed.model_dump(),
                "task_refs": [t.id for t in active_tasks(db, service)],
            }
            if parsed.safety or parsed.human_requested:
                request_handoff(
                    db,
                    service,
                    "请停止使用设备，等待工作人员安全处理"
                    if parsed.safety
                    else "等待工作人员接手；信息和材料已保留",
                )
                return {"stop": True, "understanding": parsed.model_dump()}
        result = {"understanding": parsed.model_dump(), "stop": False}
        runtime.complete(
            "understand",
            {"understanding_sha256": sha(parsed.model_dump()), "stop": False},
            recovery={"resume_from": "dispatch", "safe_after": "understand"},
        )
        return result

    async def dispatch(state):
        runtime.checkpoint("dispatch", "preparing_next_step", {})
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            evidence = facts(db, service)
            pn = value(evidence, "product")
            order_ref = value(evidence, "order_ref")
            grant = grant_for(db, service, order_ref) if order_ref else None
            tasks = active_tasks(db, service)
            inputs = []
            knowledge_task = next((t for t in tasks if t.kind in {"troubleshoot", "usage"}), None)
            order_task = next(
                (t for t in tasks if t.kind in {"logistics", "policy", "after_sales"}), None
            )
            if pn and knowledge_task:
                inputs.append(
                    (
                        knowledge_task,
                        KnowledgeInput(
                            product=pn,
                            query=knowledge_task.detail[:2000],
                            tried_step_ids=knowledge_task.state.get("tried_step_ids", []),
                        ),
                    )
                )
            if grant and order_task:
                inputs.append(
                    (
                        order_task,
                        OrderInput(
                            grant_id=grant.id,
                            order_ref=order_ref,
                            line_id=value(evidence, "line_id"),
                        ),
                    )
                )
            delegated = []
            for task, task_input in inputs:
                delegation_id = uid()
                payload = AgentDelegation(
                    delegation_id=delegation_id,
                    session_id=service.id,
                    parent_run_id=job.id,
                    service_task_id=task.id,
                    input_hash=sha(task_input.model_dump()),
                    input_evidence_version=service.evidence_version,
                    expected_task_version=task.version,
                    controller_version=service.controller_epoch,
                    parent_lease_epoch=runtime.lease.isoformat(),
                    task_input=task_input,
                    allowed_tool_ids=TOOL_ALLOWLIST[task_input.agent_role],
                    budget_ref=runtime.attempt_id,
                    deadline_at=(now() + timedelta(seconds=90)).isoformat(),
                )
                db.add(
                    Delegation(
                        id=delegation_id,
                        session_id=service.id,
                        task_id=task.id,
                        attempt_id=runtime.attempt_id,
                        role=task_input.agent_role,
                        input_hash=payload.input_hash,
                        evidence_version=service.evidence_version,
                        controller_epoch=service.controller_epoch,
                        contract=payload.model_dump(),
                    )
                )
                delegated.append(payload)
        # No more than two experts run concurrently; both share persisted atomic budgets.
        completed = await asyncio.gather(
            *(
                expert_graph(runtime, item, configured).ainvoke(
                    {"delegation": item.model_dump()}, {"recursion_limit": 8}
                )
                for item in delegated
            ),
            return_exceptions=True,
        )
        for item, result in zip(delegated, completed, strict=True):
            if isinstance(result, StaleRun):
                raise result
            if isinstance(result, BudgetExceeded):
                raise result
            if isinstance(result, Exception):
                # One failed specialist must not discard the other's verified result.
                runtime.fail_node(
                    f"{item.task_input.agent_role}.",
                    getattr(result, "code", "EXPERT_FAILED"),
                )
                with SessionLocal.begin() as db:
                    service = db.scalar(
                        select(Service).where(Service.id == item.session_id).with_for_update()
                    )
                    if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                        raise StaleRun()
                    record = db.get(Delegation, item.delegation_id)
                    record.status = "failed"
                    record.result = {"error_code": "EXPERT_FAILED"}
        result = {"delegation_refs": [d.delegation_id for d in delegated]}
        runtime.complete(
            "dispatch",
            {
                "delegation_refs": result["delegation_refs"],
                "completed_count": sum(
                    not isinstance(item, Exception) for item in completed
                ),
            },
        )
        return result

    async def reduce(state):
        runtime.checkpoint(
            "reduce", "checking_policy", {"delegation_refs": state.get("delegation_refs", [])}
        )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            refs = []
            # Validate all results against the same input version before applying any mutation.
            valid_results = []
            failed_results = []
            for delegation_id in state.get("delegation_refs", []):
                record = db.get(Delegation, delegation_id)
                task = db.get(Task, record.task_id)
                if record.status == "failed":
                    failed_results.append((record, task))
                    continue
                if not record.result or record.status != "completed":
                    continue
                result = AgentResult.model_validate(record.result)
                binding = AgentDelegation.model_validate(record.contract)
                if (
                    result.attempt_id != runtime.attempt_id
                    or result.delegation_id != record.id
                    or result.parent_run_id != state["run_id"]
                    or result.input_hash != record.input_hash
                    or result.input_evidence_version != service.evidence_version
                    or binding.expected_task_version != task.version
                    or binding.controller_version != service.controller_epoch
                    or binding.parent_lease_epoch != runtime.lease.isoformat()
                    or result.result.agent_role != record.role
                ):
                    record.status = "superseded"
                    continue
                valid_results.append((result, task))
            for record, task in failed_results:
                if record.role == "order":
                    put_fact(
                        db,
                        service,
                        "order_result",
                        {
                            "status": "error",
                            "lines": [],
                        },
                        record.id,
                        kind="authorized_tool",
                    )
                elif record.role == "knowledge":
                    task.state = {**task.state, "knowledge": {"status": "error", "sources": []}}
            for result, task in valid_results:
                refs.append(result.result_id)
                if result.result.agent_role == "order":
                    output = result.result.model_dump(exclude={"agent_role"})
                    put_fact(
                        db,
                        service,
                        "order_result",
                        output,
                        result.result_id,
                        kind="authorized_tool",
                    )
                    lines = output["lines"]
                    if len(lines) == 1 and not value(facts(db, service), "line_id"):
                        put_fact(
                            db,
                            service,
                            "line_id",
                            lines[0]["line_id"],
                            result.result_id,
                            kind="authorized_tool",
                        )
                elif result.result.agent_role == "knowledge":
                    task.state = {**task.state, "knowledge": result.result.model_dump()}
                task.version += 1
            runtime.input_version = service.evidence_version
        # Rule expert runs after dependency reduction, never before order/diagnosis truth.
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                raise StaleRun()
            tasks = active_tasks(db, service)
            rule_task = next(
                (t for t in tasks if t.kind in {"after_sales", "policy", "logistics"}), None
            )
            if rule_task:
                task_input = RuleInput(
                    action=rule_task.state.get("action", "none"), task_id=rule_task.id
                )
                binding = AgentDelegation(
                    delegation_id=uid(),
                    session_id=service.id,
                    parent_run_id=state["run_id"],
                    service_task_id=rule_task.id,
                    input_hash=sha(task_input.model_dump()),
                    input_evidence_version=service.evidence_version,
                    expected_task_version=rule_task.version,
                    controller_version=service.controller_epoch,
                    parent_lease_epoch=runtime.lease.isoformat(),
                    task_input=task_input,
                    allowed_tool_ids=TOOL_ALLOWLIST["rule"],
                    budget_ref=runtime.attempt_id,
                    deadline_at=(now() + timedelta(seconds=60)).isoformat(),
                    dependency_result_refs=refs,
                )
                db.add(
                    Delegation(
                        id=binding.delegation_id,
                        attempt_id=runtime.attempt_id,
                        session_id=service.id,
                        task_id=rule_task.id,
                        role="rule",
                        input_hash=binding.input_hash,
                        evidence_version=service.evidence_version,
                        controller_epoch=service.controller_epoch,
                        contract=binding.model_dump(),
                    )
                )
            else:
                binding = None
        if binding:
            await expert_graph(runtime, binding, configured).ainvoke(
                {"delegation": binding.model_dump()}, {"recursion_limit": 8}
            )
            with SessionLocal.begin() as db:
                service = db.scalar(
                    select(Service).where(Service.id == state["session_id"]).with_for_update()
                )
                if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                    raise StaleRun()
                record = db.get(Delegation, binding.delegation_id)
                if record.result and record.status == "completed":
                    result = AgentResult.model_validate(record.result)
                    task = db.get(Task, binding.service_task_id)
                    if (
                        result.delegation_id != binding.delegation_id
                        or result.attempt_id != runtime.attempt_id
                        or result.input_hash != binding.input_hash
                        or result.input_evidence_version != service.evidence_version
                        or binding.expected_task_version != task.version
                        or result.result.agent_role != "rule"
                    ):
                        record.status = "superseded"
                        raise StaleRun()
                    task.state = {**task.state, "rule": result.result.model_dump()}
                    task.version += 1
                    refs.append(result.result_id)
        result = {"result_refs": refs}
        runtime.complete("reduce", result)
        return result

    async def respond(state):
        runtime.checkpoint(
            "respond", "preparing_next_step", {"result_refs": state.get("result_refs", [])}
        )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                raise StaleRun()
            response, card, citations = decide_response(db, service, state["understanding"])
            service.agent_state = {
                **service.agent_state,
                "response": response.model_dump(),
                "action_card": card,
                "citations": citations,
                "result_refs": state.get("result_refs", []),
            }
        result = {"response": response.model_dump()}
        runtime.complete("respond", {"response_sha256": sha(result["response"])})
        return result

    graph = StateGraph(GraphState)
    graph.add_node("understand", understand)
    graph.add_node("dispatch", dispatch)
    graph.add_node("reduce", reduce)
    graph.add_node("respond", respond)
    graph.add_conditional_edges(
        START,
        lambda state: state.get("resume_from", "understand"),
        {"understand": "understand", "dispatch": "dispatch"},
    )
    graph.add_conditional_edges(
        "understand",
        lambda state: (
            END
            if state.get("stop")
            else "respond"
            if state["understanding"].get("dialogue_act")
            in {"greeting", "thanks", "acknowledgement"}
            else "dispatch"
        ),
    )
    graph.add_edge("dispatch", "reduce")
    graph.add_edge("reduce", "respond")
    graph.add_edge("respond", END)
    return await graph.compile().ainvoke(initial, {"recursion_limit": 24})


def expert_graph(runtime, binding, configured):
    async def load(state):
        runtime.checkpoint(
            f"{binding.task_input.agent_role}.load",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[binding.task_input.agent_role],
            {"delegation_id": binding.delegation_id},
        )
        runtime.complete(
            f"{binding.task_input.agent_role}.load",
            {"delegation_id": binding.delegation_id},
        )
        return {}

    async def plan(state):
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.plan",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {"delegation_id": binding.delegation_id},
        )
        default = TOOL_ALLOWLIST[role][0]
        if configured:
            choice = await structured(
                ExpertPlan,
                "Select one tool from allowed_tool_ids for this registered task. "
                "Never change arguments or delegate. "
                "Tools return truth; do not decide eligibility.",
                {
                    "task": binding.task_input.model_dump(),
                    "allowed_tool_ids": binding.allowed_tool_ids,
                },
                runtime,
            )
            if choice.tool_id not in binding.allowed_tool_ids:
                raise ProviderError("TOOL_NOT_ALLOWED")
            default = choice.tool_id
        runtime.complete(
            f"{role}.plan",
            {"delegation_id": binding.delegation_id, "tool_id": default},
        )
        return {"plan": default}

    async def tool(state):
        runtime.consume("tool")
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.tool",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {"delegation_id": binding.delegation_id, "tool_id": state["plan"]},
        )
        output, tool_run_id = await execute_agent_tool(runtime, binding, state["plan"])
        sops = []
        if role == "knowledge":
            with SessionLocal() as db:
                sops = find_sops(
                    db,
                    binding.task_input.product,
                    binding.task_input.query,
                    db.get(Service, binding.session_id),
                )
        if role == "knowledge" and configured and output.sources:
            selection = await structured(
                KnowledgeSelection,
                "Select only sources which support this symptom; empty selection means no answer. "
                "Choose a SOP only from provided published SOP IDs, never invent a step.",
                {
                    "query": binding.task_input.query,
                    "product": binding.task_input.product,
                    "sources": output.sources,
                    "published_sop_ids": [s.id for s in sops],
                },
                runtime,
            )
            if any(s not in output.source_ids for s in selection.source_ids):
                raise ProviderError("UNSUPPORTED_CITATION")
            if selection.sop_id and selection.sop_id not in {s.id for s in sops}:
                raise ProviderError("UNPUBLISHED_SOP")
            output.sources = [s for s in output.sources if s["id"] in selection.source_ids]
            output.source_ids = selection.source_ids
            output.sop_id = selection.sop_id
            output.status = "supported" if output.sources else "no_answer"
        runtime.complete(
            f"{role}.tool",
            {
                "delegation_id": binding.delegation_id,
                "tool_run_id": tool_run_id,
                "result_sha256": sha(output.model_dump()),
            },
        )
        return {"result": output.model_dump(), "tool_run_refs": [tool_run_id]}

    async def verify(state):
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.verify",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {"delegation_id": binding.delegation_id},
        )
        result = AgentResult(
            result_id=uid(),
            delegation_id=binding.delegation_id,
            attempt_id=runtime.attempt_id,
            parent_run_id=binding.parent_run_id,
            input_hash=binding.input_hash,
            input_evidence_version=binding.input_evidence_version,
            status="completed",
            result=state["result"],
            tool_run_refs=state.get("tool_run_refs", []),
            evidence_refs=binding.evidence_refs,
        )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == binding.session_id).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, binding.parent_run_id), service):
                raise StaleRun()
            record = db.get(Delegation, binding.delegation_id)
            record.status = "completed"
            record.result = result.model_dump()
        runtime.complete(
            f"{role}.verify",
            {
                "delegation_id": binding.delegation_id,
                "result_id": result.result_id,
                "result_sha256": sha(result.model_dump()),
            },
        )
        return {}

    graph = StateGraph(ExpertState)
    for name, node in (("load", load), ("plan", plan), ("tool", tool), ("verify", verify)):
        graph.add_node(name, node)
    graph.add_edge(START, "load")
    graph.add_edge("load", "plan")
    graph.add_edge("plan", "tool")
    graph.add_edge("tool", "verify")
    graph.add_edge("verify", END)
    return graph.compile()


def decide_response(db, service, understanding):
    evidence = facts(db, service)
    pn = value(evidence, "product")
    tasks = active_tasks(db, service)
    locale = understanding.get("locale", "zh-CN")
    emotion_tier = understanding.get("emotion_tier", "neutral")
    dialogue_act = understanding.get("dialogue_act", "unknown")
    missing_info = understanding.get("missing_info", [])

    def response(content, card=None, citations=(), kind="clarification", next_action="reply",
                 tone=None, evidence_bindings=None):
        stage = "waiting_user"
        if locale == "en":
            content = EN_RESPONSES.get(content, content)
            if card and card.get("kind") == "proposal":
                content = (
                    "Refund request requires staff review. Confirm to register the information."
                    if card.get("action") == "refund"
                    else "Confirm the information to register your request for staff review."
                )
        # Build claim_evidence_bindings from either explicit bindings or citations
        claim_bindings = evidence_bindings or []
        if not claim_bindings and citations:
            claim_bindings = [
                {
                    "claim_type": "troubleshooting",
                    "support_status": "supported",
                    "evidence_refs": [c["id"] for c in citations],
                }
            ]
        result = ResponseState(
            content=content,
            response_type=kind,
            locale=locale,
            emotion_tone=tone or emotion_tier,
            question_id=card.get("field") if card else None,
            next_action=next_action,
            commitment_level=(
                "candidate"
                if kind == "action_confirm"
                else "confirmed_fact"
                if kind == "text" and next_action == "none"
                else "informational"
            ),
            action_card_ref=card.get("id") if card else None,
            public_stage=stage,
            evidence_refs=[e.id for e in evidence.values() if e.status == "confirmed"],
            claim_evidence_bindings=claim_bindings,
        )
        return result, card, list(citations)

    def gate(risk, fields, verified=(), signals=(), task=None):
        result = assess_gate(
            db,
            service,
            risk=risk,
            required_fields=fields,
            verified_fields=verified,
            signal_scores_bps=signals,
            task_id=task.id if task else None,
        )
        if result.decision == "allow":
            return True
        request_handoff(db, service, "当前证据置信度不足，等待工作人员核实")
        return False

    def question(field, options=None):
        counts = service.agent_state.get("question_counts", {})
        # Typed responses do not count as ineffective attempts; repeated unanswered prompts do.
        attempts = counts.get(field, 0) + 1
        service.agent_state = {
            **service.agent_state,
            "question_counts": {**counts, field: attempts},
        }
        if attempts > 2:
            request_handoff(db, service, "当前信息仍无法核实，等待工作人员协助")
            return response("当前信息仍无法核实，已请求工作人员协助。")
        # Prefer model-driven missing_info descriptions over default FIELD_QUESTIONS
        if missing_info and field in {"product", "order_ref", "country", "seller", "sn"}:
            hint = next((m for m in missing_info if field in m.casefold()), "")
            text = hint or (
                EN_FIELD_QUESTIONS[field] if locale == "en" else FIELD_QUESTIONS[field]
            )
        else:
            text = (
                EN_FIELD_QUESTIONS[field] if locale == "en" else FIELD_QUESTIONS[field]
            )
        return response(
            text,
            {"id": uid(), "kind": "field", "field": field, "options": options or []},
        )

    if dialogue_act in {"greeting", "thanks", "acknowledgement"} and tasks:
        card = service.agent_state.get("action_card")
        previous_next_action = service.agent_state.get("response", {}).get(
            "next_action", "reply"
        )
        if previous_next_action not in {
            "none",
            "reply",
            "provide_evidence",
            "follow_step",
            "review_proposal",
            "wait_human",
            "open_source",
        }:
            previous_next_action = "reply"
        content = {
            "greeting": (
                "Hello. We can continue with the current service. Follow the current prompt, "
                "or tell me any new symptom."
                if locale == "en"
                else "你好，我们可以继续处理刚才的问题。请按当前提示操作，或补充新的现象。"
            ),
            "thanks": (
                "You're welcome. The current service context is preserved. Follow the current "
                "prompt or tell me the result."
                if locale == "en"
                else "不客气，当前问题和处理记录都保留着。请按当前提示继续，或告诉我操作结果。"
            ),
            "acknowledgement": (
                "Okay. The current step is preserved. Tell me the result after you complete it."
                if locale == "en"
                else "好的，当前处理步骤已保留。完成后请直接告诉我结果。"
            ),
        }[dialogue_act]
        return response(content, card, next_action=previous_next_action)

    if dialogue_act == "greeting":
        if locale == "en":
            content = (
                f"Hello, I'm Xiaoxu. I have this service linked to {service.product}. "
                "Tell me what is happening, when it started, and what you have already tried."
                if pn
                else "Hello, I'm Xiaoxu. Tell me the product model and what is happening. "
                "If you do not know the model yet, describe the symptom first."
            )
        else:
            content = (
                f"你好，我是小序。我已经记下这次咨询的产品是 {service.product}。"
                "请直接告诉我具体情况，例如什么时候出现、指示灯状态，以及已经尝试过什么。"
                if pn
                else "你好，我是小序。请告诉我产品型号和遇到的现象；"
                "如果暂时不确定型号，也可以先描述问题。"
            )
        return response(content)
    if dialogue_act == "thanks":
        return response(
            "You're welcome. Add any new symptom or question here whenever you need help."
            if locale == "en"
            else "不客气。如果还有新的现象或问题，直接在这里告诉我就可以。"
        )
    if dialogue_act == "acknowledgement":
        return response(
            "Okay. Continue by describing the symptom or the result of the last step."
            if locale == "en"
            else "好的。请继续描述设备现象，或者告诉我上一步操作后的结果。"
        )

    if not pn:
        opener = EMOTION_OPENERS[emotion_tier][0 if locale == "zh-CN" else 1]
        return response(
            opener,
            {"id": uid(), "kind": "field", "field": "product",
             "options": [{"value": key, "label": title} for key, title in PRODUCTS.items()]},
            kind="clarification" if emotion_tier == "neutral" else
                ("escalation" if emotion_tier == "at_risk" else "clarification"),
            tone=emotion_tier,
        )
    order_result = value(evidence, "order_result", verified=True) or {}
    line = selected_line(evidence)
    # Logistics can finish independently while diagnosis and requests stay active.
    logistics = next((t for t in tasks if t.kind == "logistics"), None)
    if logistics and order_result.get("status") == "found" and line:
        if line["delivery_status"] == "unknown":
            request_handoff(db, service, "对应包裹的物流状态无法可靠确认，等待工作人员核实")
            return response(
                "对应包裹的物流状态无法可靠确认，等待工作人员核实。",
                kind="escalation",
                next_action="wait_human",
            )
        logistics.status = "completed"
        logistics.resolution = {
            "delivered": "对应包裹的轨迹显示已送达",
            "not_delivered": "对应包裹的轨迹暂未显示送达",
        }[line["delivery_status"]]
        logistics.version += 1
        tasks = [t for t in tasks if t.id != logistics.id]
        if not tasks:
            if not gate(
                "informational",
                ["product", "order_result", "line_id"],
                ["order_result"],
                task=logistics,
            ):
                return response(
                    "当前证据不足，已请求工作人员核实。",
                    kind="escalation",
                    next_action="wait_human",
                )
            return response(
                {
                    "delivered": "对应包裹的轨迹显示已送达。",
                    "not_delivered": "对应包裹的轨迹暂未显示送达。",
                    "unknown": "对应包裹的物流状态无法可靠确认，需要工作人员核实。",
                }[line["delivery_status"]],
                kind="text",
                next_action="none",
            )
    business = next((t for t in tasks if t.kind in {"after_sales", "logistics", "policy"}), None)
    diagnostic = next((t for t in tasks if t.kind in {"troubleshoot", "usage"}), None)
    purchase = value(evidence, "verified_purchase", verified=True)
    if business:
        if not value(evidence, "order_ref") and not purchase:
            return question("order_ref")
        if not grant_for(db, service, value(evidence, "order_ref")) and not purchase:
            return question("order_access")
        if order_result.get("status") == "found" and not line:
            return question(
                "line_id",
                [
                    {
                        "value": line["line_id"],
                        "label": line["product"] or line["sku"],
                        "package": line["package_id"],
                    }
                    for line in order_result["lines"]
                ],
            )
        decision = evaluate(db, service, business)
        business.state = {**business.state, "rule": decision.model_dump()}
        if decision.status == "blocked":
            business.status = "rejected"
            business.resolution = decision.reason_codes[0]
            return response(
                "当前条件不支持此办理申请，已保存核验结果；如需复核，可以请求工作人员。",
                kind="text",
                next_action="none",
            )
        if decision.status == "manual_review" and decision.reason_codes != [
            "REFUND_POLICY_MISSING"
        ]:
            request_handoff(db, service, "现有购买或政策证据无法核实，等待工作人员核实")
            return response(
                "现有购买或政策证据无法核实，等待工作人员核实。",
                kind="escalation",
                next_action="wait_human",
            )
        if business.kind == "policy" and (line or purchase):
            verified_field = "order_result" if line else "verified_purchase"
            if not gate(
                "informational",
                ["product", verified_field],
                [verified_field],
                task=business,
            ):
                return response(
                    "当前证据不足，已请求工作人员核实。",
                    kind="escalation",
                    next_action="wait_human",
                )
            status = warranty_status(line or purchase)
            if status == "unknown":
                request_handoff(db, service, "现有购买日期或保修日期无法核实，等待工作人员复核")
            else:
                business.status = "completed"
            return response(
                {
                    "valid": "订单来源记录显示该商品仍在保修期内。",
                    "expired": "订单来源记录显示该商品已超过保修截止日期。",
                    "unknown": "现有购买日期或保修日期无法核实，需要工作人员复核。",
                }[status],
                kind="text",
                next_action="none",
                evidence_bindings=[{
                    "claim_type": "warranty",
                    "support_status": "supported",
                    "evidence_refs": [e.id for e in evidence.values()
                                     if e.field in {"order_result", "verified_purchase"}
                                     and e.status == "confirmed"],
                }],
            )
        if decision.missing_fields and decision.missing_fields[0] != "diagnosis":
            return question(decision.missing_fields[0])
        if business.kind == "after_sales" and (
            decision.status == "eligible" or decision.reason_codes == ["REFUND_POLICY_MISSING"]
        ):
            proposal = create_proposal(db, service, business)
            return response(
                proposal["summary"] + "。请核对并确认登记。",
                {"id": proposal["id"], "kind": "proposal", **proposal},
                kind="action_confirm",
                next_action="review_proposal",
            )
    if diagnostic:
        knowledge = diagnostic.state.get("knowledge", {})
        if diagnostic.state.get("sop_exhausted"):
            if business and business.state.get("action") == "replacement":
                return question("diagnosis")
            request_handoff(db, service, "官方排障已结束但故障仍存在，等待工作人员继续处理")
            return response("已保留排障步骤和反馈，等待工作人员继续处理。")
        sop_id = knowledge.get("sop_id")
        if sop_id:
            from app.agent.domain import sop_valid
            from app.db import SOP

            sop = db.get(SOP, sop_id)
            if sop and sop_valid(db, sop, service):
                index = diagnostic.state.get("step_index", 0)
                if (
                    sop.product == pn
                    and sop.version == diagnostic.state.get("sop_version", sop.version)
                    and index < min(5, len(sop.steps))
                ):
                    step = sop.steps[index]
                    if not step_preconditions_met(db, service, step) or not gate(
                        "guidance",
                        ["product"],
                        signals=[10000],
                        task=diagnostic,
                    ):
                        request_handoff(
                            db,
                            service,
                            "排障步骤前置条件或证据置信度不足，等待工作人员核实",
                        )
                        return response(
                            "当前步骤条件尚未满足，已请求工作人员协助。",
                            kind="escalation",
                            next_action="wait_human",
                        )
                    step_id = f"{sop.id}:{sop.version}:{index}"
                    diagnostic.state = {
                        **diagnostic.state,
                        "sop_id": sop.id,
                        "sop_version": sop.version,
                        "product": pn,
                        "step_index": index,
                        "issued_step_id": step_id,
                    }
                    return response(
                        step["instruction"],
                        {
                            "id": step_id,
                            "kind": "step",
                            "task_id": diagnostic.id,
                            "step_id": step_id,
                            "instruction": step["instruction"],
                            "expected_observation": step["expected_observation"],
                            "stop_condition": step["stop_condition"],
                        },
                        knowledge.get("sources", []),
                        "troubleshoot_guide",
                        "follow_step",
                    )
        sources = knowledge.get("sources", [])
        if knowledge.get("status") == "error":
            raise ProviderError("KNOWLEDGE_EXPERT_FAILED")
        if diagnostic.kind == "usage" and sources:
            if not gate("guidance", ["product"], signals=[9000], task=diagnostic):
                return response(
                    "当前资料适用性仍需核实，已请求工作人员协助。",
                    kind="escalation",
                    next_action="wait_human",
                )
            diagnostic.status = "completed"
            return response(
                "已找到适用于该产品的资料，请查看原文和适用条件。",
                citations=sources,
                kind="text",
                next_action="open_source",
            )
        if not sources or diagnostic.kind == "troubleshoot":
            request_handoff(db, service, "尚无足够依据或已发布排障步骤，等待工作人员协助")
            return response(
                "当前缺少适用的官方排障依据，已保留问题并请求工作人员协助。",
                citations=sources,
                kind="escalation",
                next_action="wait_human",
            )
    # L3 closure: when all tasks are resolved, offer satisfaction survey.
    if not tasks and service.automation_outcome:
        service.conversation_status = "closed"
        nss_labels = [
            (5, "非常满意", "Very Satisfied"),
            (4, "满意", "Satisfied"),
            (3, "一般", "Neutral"),
            (2, "不满意", "Dissatisfied"),
            (1, "非常不满意", "Very Dissatisfied"),
        ]
        return response(
            "感谢您的耐心等待！请问您对本次服务满意吗？",
            {
                "id": uid(),
                "kind": "satisfaction",
                "options": [
                    {"value": v, "label": zh if locale == "zh-CN" else en}
                    for v, zh, en in nss_labels
                ],
            },
            kind="text",
            next_action="reply",
            tone="neutral",
        )
    if locale == "en":
        return response(
            "I have the context from this service, but I still cannot identify the request. "
            "Describe the specific symptom or the result of the previous step."
        )
    return response(
        f"我已经记下产品是 {service.product}，但还没识别出这次要处理的具体问题。"
        "请描述设备现象，或者直接告诉我上一步操作后的结果。"
    )
