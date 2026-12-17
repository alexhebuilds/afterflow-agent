"""Clarification, evidence gates and customer-facing responses."""

import re

from sqlalchemy import select

from app.agent.behavior_contract import behavior_contract_ref, validate_response_behavior
from app.agent.clarification import consume_clarification
from app.agent.dealer_skill import DEALER_REQUIRED_FIELDS, build_dealer_intake_card
from app.agent.domain import (
    closure_allowed,
    create_proposal,
    ensure_satisfaction_invitation,
    evaluate,
    facts,
    grant_for,
    product_options,
    request_handoff,
    selected_line,
    sha,
    step_preconditions_met,
    value,
)
from app.agent.emotion import apply_response_strategy, tone_for
from app.agent.gating import assess_gate
from app.agent.provider import ProviderError
from app.agent.question_ranking import candidate as question_candidate
from app.agent.return_policy import (
    current_message_image_id,
    purchase_review_directive,
    refund_intake_directive,
)
from app.agent.runtime import StaleRun
from app.agent.schemas import QAAcceptance, ResponseState, RuleDecision
from app.agent.turn.materials import visual_clarification_required
from app.agent.turn.questions import ranked_question
from app.agent.turn_context import active_tasks
from app.care import care_card_greeting
from app.config import get_settings
from app.db import Document, Job, Service, SessionLocal, now, uid
from app.product_scope import category_options
from app.response_language import normalize_language
from app.video_recommendation import installation_preference_unclear

FIELD_QUESTIONS = {
    "product": "请确认产品类别和型号，例如扫地机器人 T2080 或吸奶器 T8D04。",
    "order_ref": "请提供需要核验的订单编号。",
    "order_access": "请上传购买凭证，由工作人员核验订单归属后继续查询。",
    "order_query": "正在核验购买信息，请稍后查看进度。",
    "line_id": "请选择这次问题对应的订单商品和包裹。",
    "received": "请确认这个包裹是否尚未收到。",
    "country": "请提供购买国家或地区代码，例如 US。",
    "seller": "请提供购买商家的名称。",
    "purchase_date": "请提供购买日期。",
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
    "purchase_date": "Provide the purchase date.",
    "sn": "Provide the product serial number (SN).",
    "address": "Provide a redacted address summary containing ***.",
    "purchase_proof": "Upload proof of purchase, then select that attachment.",
    "fault_evidence": "Upload a relevant photo, then select that attachment.",
    "diagnosis": "Complete the applicable official troubleshooting steps and report the result.",
}

# Model-driven minimal clarification (clarify.v1). Free-text completion fields
# only: product/order/dealer identity fields stay on the deterministic
# question() / dealer-card paths and never enter this enumeration.


CLARIFY_FALLBACK_QUESTIONS = {
    "symptom": "请补充描述设备出现的问题现象。",
    "error_code": "请提供设备上显示的故障代码。",
    "part": "请说明这次问题涉及哪个部件或配件。",
    "other": "请补充说明所需的信息。",
}
CLARIFY_FALLBACK_QUESTIONS_EN = {
    "symptom": "Please describe the symptom you are seeing in more detail.",
    "error_code": "Please provide the error code shown on the device.",
    "part": "Please specify which part or accessory is involved.",
    "other": "Please provide the missing information.",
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
    "已找到适用于该产品的官方文档和视频。文档用于核对步骤，视频仅作操作演示。": (
        "Official documents and videos were found for this product. "
        "Use the documents to verify steps; videos are demonstrations only."
    ),
    "已找到适用于该产品的官方视频。视频仅作操作演示，不替代文档依据。": (
        "An official video was found for this product. "
        "It is a demonstration and does not replace documented guidance."
    ),
    "你是想自己操作并查看教程，还是希望寻找安装服务？": (
        "Would you like to follow a self-service tutorial, "
        "or are you looking for an installation service?"
    ),
    "当前缺少适用的官方排障依据，已保留问题并请求工作人员协助。": (
        "Applicable official troubleshooting guidance is unavailable. "
        "Staff assistance has been requested."
    ),
    "已保存当前信息。请补充这次需要解决的问题。": (
        "Your information is saved. Describe the issue you need help with."
    ),
}


QA_ACCEPTANCE_MIN_BPS = 6000


def extractive_qa_fallback(sources: list[dict], response_language: str) -> str | None:
    """Return a bounded source-grounded answer when the answer model is unavailable."""
    for source in sources:
        if source.get("support_status") not in {None, "supported"}:
            continue
        content = re.sub(r"\s+", " ", str(source.get("content") or "")).strip()
        if not content:
            continue
        excerpt = content[:1800].rstrip()
        if len(content) > len(excerpt):
            excerpt += "..."
        prefix = (
            "According to the retrieved official source: "
            if normalize_language(response_language).startswith("en")
            else "根据检索到的官方资料："
        )
        return f"{prefix}{excerpt}"
    return None


def decide_response(
    db,
    service,
    understanding,
    *,
    run_id=None,
    qa_acceptance=None,
    product_confirmed_this_turn=False,
    blackboard=None,
):
    evidence = facts(db, service)
    pn = value(evidence, "product")
    tasks = active_tasks(db, service)
    if blackboard:
        deferred = blackboard.get("deferred", {})
        tasks = [
            task for task in tasks
            if task.id not in deferred
            or deferred[task.id] in {"MISSING_REQUIRED_INPUT", "PRODUCT_UNCONFIRMED"}
        ]
    locale = understanding.get("locale", "zh-CN")
    response_language = normalize_language(understanding.get("response_language") or locale)
    emotion_state = service.agent_state.get("emotion", {})
    emotion_assessment = emotion_state.get("assessment", {})
    emotion_strategy = emotion_state.get("strategy", {})
    emotion_tier = tone_for(emotion_assessment.get("level", "neutral"))
    dialogue_act = understanding.get("dialogue_act", "unknown")
    missing_info = understanding.get("missing_info", [])

    def response(
        content,
        card=None,
        citations=(),
        kind="clarification",
        next_action="reply",
        tone=None,
        evidence_bindings=None,
    ):
        stage = "waiting_human" if next_action == "wait_human" else "waiting_user"
        if locale == "en":
            content = EN_RESPONSES.get(content, content)
            if card and card.get("kind") == "proposal":
                content = (
                    "Refund request requires staff review. Confirm to register the information."
                    if card.get("action") == "refund"
                    else "Confirm the information to register your request for staff review."
                )
        content = apply_response_strategy(content, emotion_state, locale)
        # Build claim_evidence_bindings from either explicit bindings or citations
        claim_bindings = evidence_bindings if evidence_bindings is not None else []
        if evidence_bindings is None and not claim_bindings and citations:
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
            response_language=response_language,
            emotion_tone=tone or emotion_tier,
            emotion_strategy=emotion_strategy.get("code", "standard"),
            question_id=(card.get("question_id") or card.get("field") if card else None),
            next_action=next_action,
            commitment_level=(
                "candidate"
                if kind == "action_confirm"
                else (
                    "confirmed_fact"
                    if kind == "text" and next_action == "none"
                    else "informational"
                )
            ),
            action_card_ref=card.get("id") if card else None,
            public_stage=stage,
            evidence_refs=[e.id for e in evidence.values() if e.status == "confirmed"],
            claim_evidence_bindings=claim_bindings,
        )
        citation_list = list(citations)
        validate_response_behavior(
            result,
            card=card,
            citations=citation_list,
            handoff_requested=service.handoff,
        )
        return result, card, citation_list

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

    def clarification(
        field,
        content,
        card=None,
        *,
        next_action="reply",
        tone=None,
        source="deterministic",
    ):
        if not consume_clarification(service, field, source):
            request_handoff(db, service, "当前信息仍无法核实，等待工作人员协助")
            return response(
                "当前信息仍无法核实，已请求工作人员协助。",
                kind="escalation",
                next_action="wait_human",
            )
        return response(
            content,
            card,
            kind="clarification",
            next_action=next_action,
            tone=tone,
        )

    def question(field, options=None):
        preferred = question_candidate(
            field,
            "task_dependency",
            task_ids=[item.id for item in tasks],
            answerability="choice" if options else "free_text",
            user_burden=1,
            is_required=True,
            risk_level="high"
            if any(item.kind in {"after_sales", "logistics", "policy"} for item in tasks)
            else "normal",
            options=options or [],
        )
        selected, ranking_audit = ranked_question(
            db,
            service,
            understanding,
            preferred,
        )
        if not selected:
            request_handoff(db, service, "当前信息仍无法核实，等待工作人员协助")
            return response(
                "当前信息仍无法核实，已请求工作人员协助。",
                kind="escalation",
                next_action="wait_human",
            )
        field = selected.field
        service.agent_state = {
            **service.agent_state,
            "question_ranking": ranking_audit,
        }
        # Prefer model-driven missing_info descriptions over default FIELD_QUESTIONS
        if missing_info and field in {
            "product",
            "order_ref",
            "country",
            "seller",
            "purchase_date",
            "sn",
        }:
            hint = next((m for m in missing_info if field in m.casefold()), "")
            if hint.strip().casefold() == field:
                hint = ""
            text = hint or (EN_FIELD_QUESTIONS[field] if locale == "en" else FIELD_QUESTIONS[field])
        else:
            questions = EN_FIELD_QUESTIONS if locale == "en" else FIELD_QUESTIONS
            fallback = (
                CLARIFY_FALLBACK_QUESTIONS_EN if locale == "en" else CLARIFY_FALLBACK_QUESTIONS
            )
            text = selected.question or questions.get(
                field,
                fallback.get(field, fallback["other"]),
            )
        return clarification(
            field,
            text,
            {
                "id": uid(),
                "kind": "field",
                "field": field,
                "question_id": selected.question_id,
                "options": [item.model_dump() for item in selected.options],
            },
            source="task_dependency",
        )

    if emotion_strategy.get("handoff_required"):
        reason = (
            "Complaint risk recorded. The conversation and submitted materials have been "
            "escalated for priority staff review; you do not need to repeat the issue."
            if locale == "en"
            else "已记录投诉风险并优先升级给工作人员；现有对话和材料会一并交接，您无需重复描述。"
        )
        service.agent_state = {
            **service.agent_state,
            "pending_handoff": {
                "reason": reason,
                "source": "emotion_policy",
                "queue_priority": emotion_strategy.get("queue_priority", 100),
            },
        }
        return response(
            reason,
            kind="escalation",
            next_action="wait_human",
        )

    part_assessment_fact = evidence.get("part_assessment")
    part_assessment = part_assessment_fact.value.get("value", {}) if part_assessment_fact else {}
    if part_assessment.get("safety_hazard"):
        reason = "图片或视频显示可能存在漏液、烧蚀等安全风险。请停止使用设备，等待工作人员复核。"
        request_handoff(db, service, reason)
        return response(reason, kind="escalation", next_action="wait_human")

    visual_conflict = evidence.get("visual_product_conflict")
    if visual_conflict and visual_conflict.status == "conflict":
        candidate_fact = evidence.get("visual_product_candidates")
        candidate_payload = candidate_fact.value.get("value", {}) if candidate_fact else {}
        candidates = list(dict.fromkeys([pn, *candidate_payload.get("product_numbers", [])]))
        options = product_options([item for item in candidates if item])
        return clarification(
            "product",
            (
                "The product visible in the image conflicts with the confirmed model. "
                "Please select the actual product for this request."
                if locale == "en"
                else "图片中的产品线索与已确认型号不一致。请确认本次需要处理的实际产品。"
            ),
            {
                "id": uid(),
                "kind": "field",
                "field": "product",
                "options": [{"value": key, "label": title} for key, title in options.items()],
            },
        )

    product_scope = service.agent_state.get("product_scope") or {}
    material_context = service.agent_state.get("material_context") or {}
    purchase_proof_refs = material_context.get("purchase_proof_refs") or []
    if not pn and purchase_proof_refs:
        candidate_numbers = (understanding.get("product_resolution") or {}).get(
            "candidate_product_numbers", []
        )
        options = product_options(candidate_numbers) if candidate_numbers else {}
        return response(
            (
                "A purchase document was detected and its visible fields were saved as "
                "unconfirmed candidates for this service. Select the product this request is for."
                if locale == "en"
                else "已识别为购买凭证，并将可见信息作为本服务内的待确认候选保存。"
                "请选择本次需要处理的产品。"
            ),
            {
                "id": uid(),
                "kind": "field",
                "field": "product",
                "options": [{"value": key, "label": title} for key, title in options.items()],
            },
            kind="clarification",
            tone=emotion_tier,
        )
    pending_product_category = service.agent_state.get("pending_product_category") or {}
    if (
        not pn
        and product_scope.get("status") == "needs_category"
        and pending_product_category.get("attachment_refs")
    ):
        options = category_options()
        return clarification(
            "product_category",
            (
                "Select the product category first. The image will then be analyzed only "
                "against products in that category."
                if locale == "en"
                else "请先确认产品大类。确认后，系统只会在该品类范围内调用视觉模型识别具体产品。"
            ),
            {
                "id": uid(),
                "kind": "field",
                "field": "product_category",
                "options": [{"value": key, "label": title} for key, title in options.items()],
            },
            tone=emotion_tier,
            source="product_category",
        )

    # Product identity comes before fault-area evidence. An image-only turn may
    # legitimately be too weak for diagnosis while still producing useful
    # catalog matches. Show those matches as selectable product cards instead
    # of asking for a fault close-up before the product is even established.
    if not pn:
        visual_catalog = evidence.get("visual_catalog_candidates")
        visual_candidate_numbers = []
        if visual_catalog and visual_catalog.status == "inferred":
            visual_candidate_numbers = [
                item.get("product_number")
                for item in visual_catalog.value.get("value", {}).get("candidates", [])
                if item.get("product_number")
            ]
        candidate_numbers = visual_candidate_numbers or (
            understanding.get("product_resolution") or {}
        ).get("candidate_product_numbers", [])
        options = product_options(candidate_numbers) if candidate_numbers else {}
        if options:
            return clarification(
                "product",
                (
                    "The image search produced possible products, but it cannot confirm a "
                    "model. Select the actual product."
                    if locale == "en" and visual_candidate_numbers
                    else "图片外观检索只能给出候选，不能确认型号。请选择实际产品。"
                    if visual_candidate_numbers
                    else EN_FIELD_QUESTIONS["product"]
                    if locale == "en"
                    else FIELD_QUESTIONS["product"]
                ),
                {
                    "id": uid(),
                    "kind": "field",
                    "field": "product",
                    "options": [{"value": key, "label": title} for key, title in options.items()],
                },
                tone=emotion_tier,
                source="product_identity",
            )

    part_clarification = evidence.get("visual_part_clarification")
    if part_clarification and part_clarification.status == "inferred":
        payload = part_clarification.value.get("value", {})
        return clarification(
            "fault_evidence",
            payload.get("prompt", "当前影像不足以确认部件缺失，请补拍完整视角。"),
            {
                "id": uid(),
                "kind": "field",
                "field": "fault_evidence",
                "options": [],
            },
            next_action="provide_evidence",
            source="visual_part",
        )

    visual_clarification = evidence.get("visual_clarification")
    if visual_clarification and visual_clarification.status == "inferred":
        payload = visual_clarification.value.get("value", {})
        blocking = payload.get("blocking")
        if blocking is None:
            # Old evidence rows did not record this decision. Re-evaluate them from
            # the current turn so a later actionable text description can proceed.
            blocking = visual_clarification_required(understanding)
        if blocking:
            return clarification(
                "fault_evidence",
                payload.get(
                    "prompt",
                    "当前图片无法形成可核验的区域证据，请补拍故障部位。",
                ),
                {
                    "id": uid(),
                    "kind": "field",
                    "field": "fault_evidence",
                    "options": [],
                },
                next_action="provide_evidence",
                source="visual_quality",
            )

    if (
        dialogue_act in {"greeting", "thanks", "acknowledgement"}
        and tasks
        # 「确认型号」轮：本轮刚确认产品、排障任务首次具备检索与作答条件，
        # 不按应答语短路，继续走到 QA 裁决/排障步骤输出。
        and not product_confirmed_this_turn
    ):
        card = service.agent_state.get("action_card")
        previous_next_action = service.agent_state.get("response", {}).get("next_action", "reply")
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
        care_prefix = care_card_greeting(service.agent_state.get("care_card"), locale)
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
        if care_prefix:
            content = f"{care_prefix}{content}"
        return response(content)
    if dialogue_act == "thanks":
        return response(
            "You're welcome. Add any new symptom or question here whenever you need help."
            if locale == "en"
            else "不客气。如果还有新的现象或问题，直接在这里告诉我就可以。"
        )
    if dialogue_act == "acknowledgement" and not product_confirmed_this_turn:
        return response(
            "Okay. Continue by describing the symptom or the result of the last step."
            if locale == "en"
            else "好的。请继续描述设备现象，或者告诉我上一步操作后的结果。"
        )

    if not pn:
        visual_catalog = evidence.get("visual_catalog_candidates")
        visual_candidate_numbers = []
        if visual_catalog and visual_catalog.status == "inferred":
            visual_candidate_numbers = [
                item.get("product_number")
                for item in visual_catalog.value.get("value", {}).get("candidates", [])
                if item.get("product_number")
            ]
        candidate_numbers = (understanding.get("product_resolution") or {}).get(
            "candidate_product_numbers", []
        ) or visual_candidate_numbers
        options = product_options(candidate_numbers) if candidate_numbers else {}
        return clarification(
            "product",
            (
                "The image search produced possible products, but it cannot confirm a model. "
                "Select the actual product."
                if locale == "en" and visual_candidate_numbers
                else (
                    "图片外观检索只能给出候选，不能确认型号。请选择实际产品。"
                    if visual_candidate_numbers
                    else (
                        EN_FIELD_QUESTIONS["product"]
                        if locale == "en"
                        else FIELD_QUESTIONS["product"]
                    )
                )
            ),
            {
                "id": uid(),
                "kind": "field",
                "field": "product",
                "options": [{"value": key, "label": title} for key, title in options.items()],
            },
            tone=emotion_tier,
            source="product_identity",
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
    defer_refund = False
    if business and business.state.get("action") == "refund":
        refund_directive = refund_intake_directive(
            db,
            service,
            business,
            diagnostic,
            understanding,
            emotion_state,
            locale,
        )
        defer_refund = refund_directive.get("defer", False)
        if refund_directive.get("content"):
            return response(
                refund_directive["content"],
                kind=refund_directive["kind"],
                next_action=refund_directive["next_action"],
            )
    defer_purchase_review = False
    order_ref = value(evidence, "order_ref")
    if (
        business
        and not defer_refund
        and order_ref
        and not purchase
        and not grant_for(db, service, order_ref)
    ):
        proof_image_id = current_message_image_id(db, run_id)
        review_directive = purchase_review_directive(
            service,
            image_received=proof_image_id is not None,
            proof_id=proof_image_id,
            diagnostic=diagnostic,
            locale=locale,
        )
        if review_directive:
            defer_purchase_review = review_directive.get("defer", False)
            if review_directive.get("content"):
                return response(
                    review_directive["content"],
                    kind=review_directive["kind"],
                    next_action=review_directive["next_action"],
                )
    if business and not defer_refund and not defer_purchase_review:
        if not value(evidence, "order_ref") and not purchase:
            order_candidate = evidence.get("order_ref")
            if order_candidate and order_candidate.status == "inferred":
                candidate_value = str(order_candidate.value.get("value") or "").strip()
                if candidate_value:
                    return question(
                        "order_ref",
                        [
                            {
                                "value": candidate_value,
                                "label": (
                                    f"Confirm order {candidate_value}"
                                    if locale == "en"
                                    else f"确认订单号 {candidate_value}"
                                ),
                            }
                        ],
                    )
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
        if (
            order_result.get("status") == "not_found"
            and not purchase
            and not all(value(evidence, field) for field in DEALER_REQUIRED_FIELDS)
        ):
            card = build_dealer_intake_card(db, service, evidence, card_id=uid())
            return clarification(
                "dealer_intake",
                "官方订单暂未找到。已把本轮提取到的购买信息填入卡片，请核对并补充缺失内容。",
                card,
                next_action=(
                    "provide_evidence" if "purchase_proof" in card["missing_fields"] else "reply"
                ),
                source="dealer_intake",
            )
        rule_context = business.state.get("rule_context", {})
        cached_rule = business.state.get("rule")
        if (
            cached_rule
            and rule_context.get("run_id") == run_id
            and rule_context.get("evidence_version") == service.evidence_version
            and rule_context.get("action") == business.state.get("action", "none")
        ):
            decision = RuleDecision.model_validate(cached_rule)
        else:
            decision = evaluate(db, service, business)
            business.state = {
                **business.state,
                "rule": decision.model_dump(),
                "rule_context": {
                    "run_id": run_id,
                    "evidence_version": service.evidence_version,
                    "action": business.state.get("action", "none"),
                },
            }
            business.version += 1
        if business.kind == "policy" and decision.warranty:
            if not gate(
                "informational",
                ["product", "order_result" if line else "verified_purchase"],
                ["order_result" if line else "verified_purchase"],
                task=business,
            ):
                return response(
                    "当前证据不足，已请求工作人员核实。",
                    kind="escalation",
                    next_action="wait_human",
                )
            status = decision.warranty.status
            if status == "unknown":
                request_handoff(db, service, "现有购买日期或保修日期无法核实，等待工作人员复核")
            else:
                business.status = "completed"
            return response(
                {
                    "valid": (
                        "订单来源记录显示该商品仍在保修期内。下一步可继续排障，"
                        "故障仍未解决时再核验具体售后动作。"
                    ),
                    "expired": (
                        "订单来源记录显示该商品已超过保修截止日期。"
                        "当前不能承诺免费换货或寄修；如需继续处理，"
                        "可请求工作人员评估可用方案。"
                    ),
                    "unknown": "现有购买日期或保修日期无法核实，已保留当前材料并请求工作人员复核。",
                }[status],
                kind="escalation" if status == "unknown" else "text",
                next_action="wait_human" if status == "unknown" else "none",
                evidence_bindings=[
                    {
                        "claim_type": "warranty",
                        "support_status": "insufficient" if status == "unknown" else "supported",
                        "evidence_refs": decision.warranty.evidence_refs,
                    }
                ],
            )
        if decision.status == "blocked":
            business.status = "rejected"
            business.resolution = decision.reason_codes[0]
            if decision.reason_codes == ["UNAUTHORIZED_DEALER_REFERRED"]:
                service.automation_outcome = "seller_referred"
                service.next_action = "请联系原销售商继续处理该订单"
                return response(
                    "购买凭证已核验为非授权销售渠道，官方换货或补发流程不能受理。"
                    "请携带当前凭证联系原销售商继续处理；本次核验结果已保存。",
                    kind="text",
                    next_action="none",
                )
            if decision.reason_codes == ["WARRANTY_EXPIRED"]:
                return response(
                    "已核验该商品超过保修截止日期，当前不能自动进入免费换货流程。"
                    "现有订单、排障和材料会保留在本次服务中；如需继续处理，可请求工作人员评估其他方案。",
                    kind="text",
                    next_action="none",
                    evidence_bindings=[
                        {
                            "claim_type": "warranty",
                            "support_status": "supported",
                            "evidence_refs": (
                                decision.warranty.evidence_refs if decision.warranty else []
                            ),
                        }
                    ],
                )
            return response(
                "当前条件不支持此办理申请，已保存核验结果；如需复核，可以请求工作人员。",
                kind="text",
                next_action="none",
            )
        if decision.status == "manual_review" and decision.reason_codes != [
            "REFUND_POLICY_MISSING"
        ]:
            repair_review = decision.reason_codes == ["REPAIR_POLICY_REVIEW_REQUIRED"]
            handoff_reason = (
                "质保结果已核验，但当前缺少可自动执行的寄修资格、费用与寄送政策，等待工作人员评估"
                if repair_review
                else "现有购买或政策证据无法核实，等待工作人员核实"
            )
            request_handoff(db, service, handoff_reason)
            return response(
                (
                    "已保存质保结果和现有材料。寄修还需要工作人员确认适用地区、费用、"
                    "寄送责任和维修协议，当前不会替你提交或承诺维修结果。"
                    if repair_review
                    else "现有购买或政策证据无法核实，等待工作人员核实。"
                ),
                kind="escalation",
                next_action="wait_human",
            )
        if decision.missing_fields and decision.missing_fields[0] != "diagnosis":
            return question(decision.missing_fields[0])
        if business.kind == "after_sales" and (
            decision.status == "eligible" or decision.reason_codes == ["REFUND_POLICY_MISSING"]
        ):
            proposal = create_proposal(db, service, business, decision=decision)
            return response(
                proposal["summary"] + "。请核对并确认登记。",
                {"id": proposal["id"], "kind": "proposal", **proposal},
                kind="action_confirm",
                next_action="review_proposal",
            )
    if diagnostic:
        if (
            diagnostic.kind == "usage"
            and installation_preference_unclear(diagnostic.detail)
        ):
            return clarification(
                "installation_preference",
                "你是想自己操作并查看教程，还是希望寻找安装服务？",
                next_action="reply",
                source="installation_preference",
            )
        knowledge = diagnostic.state.get("knowledge", {})
        resources = knowledge.get("resources", [])
        hypotheses = diagnostic.state.get("diagnostic_hypotheses", knowledge.get("hypotheses", []))
        hypothesis_bindings = [
            {
                "claim_type": "diagnostic_hypothesis",
                "hypothesis_id": item["hypothesis_id"],
                "support_status": item["status"],
                "evidence_refs": item.get("supporting_evidence_refs", []),
                "contradicting_evidence_refs": item.get("contradicting_evidence_refs", []),
                "score_kind": item["score_kind"],
                "next_test_ids": item.get("next_test_ids", []),
            }
            for item in hypotheses
        ]
        if diagnostic.state.get("sop_exhausted"):
            if business and business.state.get("action") == "replacement":
                return question("diagnosis")
            request_handoff(db, service, "官方排障已结束但故障仍存在，等待工作人员继续处理")
            return response(
                "已保留排障步骤和反馈，等待工作人员继续处理。",
                kind="escalation",
                next_action="wait_human",
            )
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
                    citations = [
                        *knowledge.get("sources", []),
                        *resources,
                    ]
                    citation_ids = {item["id"] for item in citations}
                    for source_id in dict.fromkeys([step.get("source_id"), *sop.source_ids]):
                        if not source_id or source_id in citation_ids:
                            continue
                        source = db.get(Document, source_id)
                        if not source or source.visibility != "public" or not source.sha256:
                            continue
                        citations.append(
                            {
                                "id": source.id,
                                "document_id": source.id,
                                "title": source.title,
                                "url": source.url,
                                "page": None,
                                "content": "",
                                "sha256": source.sha256,
                                "product_numbers": source.product_numbers,
                            }
                        )
                        citation_ids.add(source.id)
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
                        citations,
                        "troubleshoot_guide",
                        "follow_step",
                        evidence_bindings=hypothesis_bindings,
                    )
        sources = knowledge.get("sources", [])
        citations = [*sources, *resources]
        if knowledge.get("status") == "error":
            raise ProviderError("KNOWLEDGE_EXPERT_FAILED")
        if knowledge.get("retrieval_status") == "conflict":
            request_handoff(
                db,
                service,
                "已发布资料存在未解决冲突，等待工作人员核实",
            )
            return response(
                "当前已发布资料存在相互冲突的依据，系统不会选择其中一项作答；"
                "冲突来源已保留并转交工作人员核实。",
                citations=citations,
                kind="escalation",
                next_action="wait_human",
                evidence_bindings=hypothesis_bindings,
            )
        if diagnostic.kind == "usage" and citations:
            if not gate("guidance", ["product"], signals=[9000], task=diagnostic):
                return response(
                    "当前资料适用性仍需核实，已请求工作人员协助。",
                    kind="escalation",
                    next_action="wait_human",
                )
            diagnostic.status = "completed"
            has_documents = any(item.get("kind") in {"manual", "article"} for item in resources)
            has_videos = any(item.get("kind") == "video" for item in resources)
            content = "已找到适用于该产品的资料，请查看原文和适用条件。"
            if has_documents and has_videos:
                content = "已找到适用于该产品的官方文档和视频。文档用于核对步骤，视频仅作操作演示。"
            elif has_videos:
                content = "已找到适用于该产品的官方视频。视频仅作操作演示，不替代文档依据。"
            return response(
                content,
                citations=citations,
                kind="text",
                next_action="open_source",
                evidence_bindings=(
                    [
                        {
                            "claim_type": "troubleshooting",
                            "support_status": "supported",
                            "evidence_refs": [
                                source["id"] for source in sources if source.get("id")
                            ],
                        }
                    ]
                    if sources
                    else []
                ),
            )
        if not sources or diagnostic.kind == "troubleshoot":
            # 模型裁决通过（内容契合问题且置信度达标）时直接给出 QA 答案，
            # 不再一律转人工；裁决缺失或拒绝时保持原有转人工边界。
            accepted = bool(sources) and (
                qa_acceptance is not None
                and qa_acceptance.matches
                and qa_acceptance.confidence_bps >= QA_ACCEPTANCE_MIN_BPS
            )
            fallback_answer = (
                extractive_qa_fallback(sources, response_language)
                if sources and qa_acceptance is None
                else None
            )
            if accepted or fallback_answer:
                if not gate("guidance", ["product"], signals=[9000], task=diagnostic):
                    return response(
                        "当前资料适用性仍需核实，已请求工作人员协助。",
                        kind="escalation",
                        next_action="wait_human",
                    )
                diagnostic.status = "completed"
                diagnostic.state = {
                    **diagnostic.state,
                    "qa_answered": True,
                    "qa_answer_mode": (
                        "model" if accepted else "extractive_provider_fallback"
                    ),
                }
                return response(
                    qa_acceptance.answer if accepted else fallback_answer,
                    citations=sources,
                    kind="text",
                    next_action="open_source",
                    evidence_bindings=hypothesis_bindings,
                )
            request_handoff(db, service, "尚无足够依据或已发布排障步骤，等待工作人员协助")
            # 检索知识失败是本次转入人工的起因：持久化信号，供服务结束点
            # （satisfaction/close）自动触发工单沉淀，让人工解决方案回流知识库。
            service.agent_state = {
                **service.agent_state,
                "knowledge_gap": {
                    "task_id": diagnostic.id,
                    "product": knowledge.get("product"),
                    "status": knowledge.get("status") or "no_answer",
                    "at": now().isoformat(),
                },
            }
            return response(
                "当前缺少适用的官方排障依据，已保留问题并请求工作人员协助。",
                citations=citations,
                kind="escalation",
                next_action="wait_human",
                evidence_bindings=hypothesis_bindings,
            )
    # Closing and rating share one domain predicate. The current graph job is
    # excluded because it is the job producing this invitation.
    if (
        not tasks
        and service.automation_outcome
        and closure_allowed(db, service, exclude_job_id=run_id)
    ):
        invitation = ensure_satisfaction_invitation(service)
        if not invitation:
            return response(
                "本次服务已完成并记录。",
                kind="text",
                next_action="none",
                tone="neutral",
            )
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
                "id": invitation["id"],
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

async def evaluate_qa_acceptance(runtime, session_id, structured):
    """排障意图无结构化 SOP 时的模型裁决：知识专家返回的 QA 内容（含检索
    置信度评分）是否直接回答了用户当前的问题。返回 None 表示不适用或
    模型不可用，调用方保持既有转人工路径。"""
    settings = get_settings()
    if not (settings.llm_api_key and settings.llm_model):
        return None
    with SessionLocal() as db:
        service = db.get(Service, session_id)
        if not service:
            return None
        diagnostic = next((t for t in active_tasks(db, service) if t.kind == "troubleshoot"), None)
        if not diagnostic or diagnostic.state.get("sop_exhausted"):
            return None
        knowledge = diagnostic.state.get("knowledge", {})
        sources = knowledge.get("sources", [])
        if not sources or knowledge.get("sop_id") or knowledge.get("status") == "error":
            return None
        understanding = service.agent_state.get("understanding", {})
        question = understanding.get("symptom") or (
            service.agent_state.get("normalized_request") or {}
        ).get("objective")
        payload = {
            "question": question,
            "product": understanding.get("product_resolution", {}).get("product_number"),
            "locale": understanding.get("locale"),
            "response_language": understanding.get("response_language", "zh-CN"),
            "sources": [
                {
                    "id": item.get("id"),
                    "title": item.get("title"),
                    "content": item.get("content"),
                    "confidence": item.get("confidence"),
                    "support_bps": item.get("support_bps"),
                    "support_status": item.get("support_status"),
                    "retrieval_mode": (item.get("retrieval") or {}).get("mode"),
                }
                for item in sources[:5]
            ],
        }
    try:
        return await structured(
            QAAcceptance,
            "Judge whether the retrieved official QA sources directly answer the "
            "user's troubleshoot question for this product; treat the reported "
            "retrieval confidence scores as evidence, not proof. When they match, "
            "draft the answer strictly from the source content, never invent "
            "steps or promises. Write the answer exclusively in response_language, "
            "which is the language of the user's current question. matches=false "
            "when the sources are off-topic, too "
            "generic, or contradict the question.",
            payload,
            runtime,
        )
    except ProviderError:
        return None

async def respond(runtime, state, *, structured):
    runtime.checkpoint(
        "respond",
        "preparing_next_step",
        {"result_refs": state.get("result_refs", [])},
        graph_state=state,
    )
    # 模型裁决放在事务外：避免持锁等待模型返回。
    qa_acceptance = await evaluate_qa_acceptance(runtime, state["session_id"], structured)
    with SessionLocal.begin() as db:
        service = db.scalar(
            select(Service).where(Service.id == state["session_id"]).with_for_update()
        )
        if not runtime.valid(db, db.get(Job, state["run_id"]), service):
            raise StaleRun()
        response, card, citations = decide_response(
            db, service, state["understanding"],
            run_id=state["run_id"], qa_acceptance=qa_acceptance,
            product_confirmed_this_turn=state.get("product_confirmed_this_turn", False),
            blackboard=state.get("blackboard"),
        )
        service.agent_state = {
            **service.agent_state,
            "response": response.model_dump(),
            "action_card": card,
            "citations": citations,
            "result_refs": state.get("result_refs", []),
            "behavior_contract": behavior_contract_ref(),
        }
    result = {"response": response.model_dump()}
    runtime.complete(
        "respond",
        {"response_sha256": sha(result["response"])},
        graph_state={**state, **result},
    )
    return result

async def clarify(runtime, state):
    runtime.checkpoint("clarify", "waiting_user", {}, graph_state=state)
    pending = state.get("pending_clarification") or {}
    field = pending.get("field")
    options = pending.get("options") or []
    with SessionLocal.begin() as db:
        service = db.scalar(
            select(Service).where(Service.id == state["session_id"]).with_for_update()
        )
        job = db.get(Job, state["run_id"])
        if not runtime.valid(db, job, service):
            raise StaleRun()
        understanding = service.agent_state.get("understanding") or {}
        locale = understanding.get("locale", "zh-CN")
        response_language = normalize_language(understanding.get("response_language") or locale)
        emotion_strategy = (service.agent_state.get("emotion") or {}).get("strategy", {})
        question = pending.get("question") or CLARIFY_FALLBACK_QUESTIONS.get(
            field, CLARIFY_FALLBACK_QUESTIONS["other"]
        )
        if locale == "en":
            question = pending.get("question") or CLARIFY_FALLBACK_QUESTIONS_EN.get(
                field, CLARIFY_FALLBACK_QUESTIONS_EN["other"]
            )
        if not consume_clarification(
            service,
            field or "other",
            pending.get("source") or "model",
        ):
            request_handoff(db, service, "当前信息仍无法核实，等待工作人员协助")
            response_state = ResponseState(
                content=(
                    "当前信息仍无法核实，已请求工作人员协助。"
                    if locale != "en"
                    else "The required information is still unverified. "
                    "A staff member has been requested to assist."
                ),
                response_type="escalation",
                locale=locale,
                response_language=response_language,
                emotion_strategy=emotion_strategy.get("code", "standard"),
                next_action="wait_human",
                commitment_level="informational",
                public_stage="waiting_human",
            )
            validate_response_behavior(
                response_state, card=None, citations=[], handoff_requested=True
            )
            service.agent_state = {
                **service.agent_state,
                "question_ranking": pending.get("ranking_audit", {}),
                "response": response_state.model_dump(),
                "action_card": None,
                "result_refs": state.get("result_refs", []),
                "behavior_contract": behavior_contract_ref(),
            }
            result = {"response": response_state.model_dump()}
            runtime.complete(
                "clarify",
                {"response_sha256": sha(result["response"])},
                recovery={"resume_from": "dispatch", "safe_after": "clarify"},
                graph_state={**state, **result},
            )
            return result
        card = {
            "id": uid(),
            "kind": "field",
            "field": field,
            "question": question,
            "options": options,
        }
        response_state = ResponseState(
            content=question,
            response_type="clarification",
            locale=locale,
            response_language=response_language,
            emotion_strategy=emotion_strategy.get("code", "standard"),
            question_id=pending.get("question_id") or field,
            next_action="reply",
            commitment_level="informational",
            action_card_ref=card["id"],
            public_stage="waiting_user",
        )
        validate_response_behavior(
            response_state, card=card, citations=[], handoff_requested=service.handoff
        )
        service.agent_state = {
            **service.agent_state,
            "question_ranking": pending.get("ranking_audit", {}),
            "response": response_state.model_dump(),
            "action_card": card,
            "citations": [],
            "result_refs": state.get("result_refs", []),
            "behavior_contract": behavior_contract_ref(),
        }
    result = {"response": response_state.model_dump()}
    runtime.complete(
        "clarify",
        {"response_sha256": sha(result["response"])},
        recovery={"resume_from": "dispatch", "safe_after": "clarify"},
        graph_state={**state, **result},
    )
    return result



