"""Coordinator and three bounded expert subgraphs; only reducer writes domain truth."""

import asyncio
import re
from datetime import datetime, timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from app.agent.behavior_contract import behavior_contract_ref, validate_response_behavior
from app.agent.clarification import (
    can_ask_clarification,
    consume_clarification,
)
from app.agent.dealer_skill import DEALER_REQUIRED_FIELDS, build_dealer_intake_card
from app.agent.domain import (
    TERMINAL,
    closure_allowed,
    create_proposal,
    ensure_satisfaction_invitation,
    evaluate,
    facts,
    find_sops,
    grant_for,
    invalidate_product,
    known_product,
    product_options,
    put_fact,
    request_handoff,
    selected_line,
    sha,
    step_preconditions_met,
    value,
)
from app.agent.emotion import (
    advance_emotion_state,
    apply_response_strategy,
    assess_emotion,
    merge_model_tone,
    tone_for,
)
from app.agent.gating import assess_gate
from app.agent.parts import assess_part_evidence
from app.agent.provider import ProviderError, structured
from app.agent.question_ranking import (
    candidate as question_candidate,
)
from app.agent.question_ranking import (
    collect_question_candidates,
    question_ranking_audit,
    rank_question_candidates,
)
from app.agent.return_policy import (
    current_message_image_id,
    purchase_review_directive,
    refund_intake_directive,
)
from app.agent.runtime import BudgetExceeded, StaleRun
from app.agent.schemas import (
    AgentDelegation,
    AgentResult,
    ClarificationRequest,
    ControlledProductContext,
    ExpertPlan,
    IntentCandidate,
    KnowledgeInput,
    KnowledgeSelection,
    MaterialIntake,
    NormalizedFact,
    NormalizedRequest,
    OrderInput,
    ProductResolution,
    QAAcceptance,
    QuestionCandidate,
    ResponseState,
    RuleDecision,
    RuleInput,
    Understanding,
    VisualEvidence,
    VisualProductCandidate,
)
from app.agent.task_graph import TaskPlanError, persist_task_plan
from app.agent.tools import build_diagnostic_hypotheses, execute_agent_tool
from app.agent.understanding import analyze_text, enrich_understanding, resolve_routes
from app.asr import TranscriptionError, transcribe
from app.care import care_card_greeting
from app.catalog import CatalogUnavailable
from app.config import get_settings
from app.db import (
    Attachment,
    Delegation,
    Document,
    Job,
    Message,
    Service,
    SessionLocal,
    Task,
    now,
    uid,
)
from app.knowledge_release import active_projection, sop_hash
from app.media import prepare_visual_inputs
from app.product_scope import (
    catalog_categories,
    category_options,
    compact_scope_catalog,
    resolve_product_scope,
    scope_from_visual_categories,
)
from app.query_support import (
    apply_query_support,
    empty_query_support_result,
    retrieve_query_examples,
)
from app.response_language import (
    detect_response_language,
    locale_for_language,
    normalize_language,
)
from app.video_recommendation import installation_preference_unclear
from app.visual_catalog import retrieve_visual_product_candidates

TOOL_ALLOWLIST = {
    "order": ["lookup_order", "lookup_logistics"],
    "knowledge": ["retrieve_knowledge"],
    # Eligibility is a deterministic pipeline which records dealer and warranty axes.
    # Do not spend a model call choosing aliases for the same rule computation.
    "rule": ["evaluate_case_eligibility"],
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
CLARIFIABLE_FIELDS = ("symptom", "error_code", "part", "other")
CLARIFY_INSTRUCTION = (
    "Decide whether exactly one missing free-text field blocks answering this request. "
    "Ask for at most one field per turn, only from the allowed set. "
    "needs_clarification=false when the information is already sufficient, the gap "
    "cannot be filled by a single free-text field, or the field belongs to "
    "product/order/dealer identity (those follow fixed forms). "
    "field must be one of: symptom (what happened / what to reproduce), "
    "error_code (numeric or letter-digit code shown on the device), "
    "part (which accessory or part is involved), other (any other free text). "
    "question is the user-facing prompt written in the user's locale. "
    "options are optional suggested completions (max 8); leave empty to show a "
    "free-text input. reason is an internal short note, never shown to the user."
)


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


_PURCHASE_DOCUMENT_PRIMARY = re.compile(
    r"(?:\binvoice\b|\breceipt\b|proof\s+of\s+purchase|order\s+summary|"
    r"order\s+details?|发票|收据|购买凭证|订单摘要|订单详情)",
    re.I,
)
_PURCHASE_DOCUMENT_SUPPORT = (
    re.compile(r"(?:invoice\s*(?:no\.?|number)|发票(?:号码|编号))", re.I),
    re.compile(r"(?:invoice|purchase)\s*date|order\s+placed|(?:开票|购买|下单)日期", re.I),
    re.compile(r"(?:order\s*(?:no\.?|number|#)|订单(?:号|编号))", re.I),
    re.compile(r"(?:issued\s+by|sold\s+by|seller|merchant|开票方|销售方|商家)", re.I),
    re.compile(r"(?:items?\s+total|grand\s+total|unit\s+price|VAT|价税合计|含税总额)", re.I),
)
_ORDER_REF_PATTERNS = (
    re.compile(
        r"(?im)^\s*(?:order\s*(?:number|no\.?|#)|订单(?:编号|号))"
        r"\s*[:：#-]?\s*([A-Z0-9][A-Z0-9._/-]{1,63})\s*$"
    ),
    re.compile(
        r"(?im)^\s*(?:invoice\s*(?:number|no\.?)|发票(?:编号|号码))"
        r"\s*[:：#-]?\s*([A-Z0-9][A-Z0-9._/-]{1,63})\s*$"
    ),
)
_PURCHASE_DATE_PATTERN = re.compile(
    r"(?im)^\s*(?:(?:invoice|purchase)\s*date|order\s+placed|(?:开票|购买|下单)日期)"
    r"\s*[:：-]?\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})"
)
_PURCHASE_DATE_EN_PATTERN = re.compile(
    r"(?im)^\s*order\s+placed\s*[:：-]?\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})"
)
_SELLER_PATTERN = re.compile(
    r"(?im)^\s*(?:issued\s+by|sold\s+by|seller|merchant|开票方|销售方|商家)"
    r"\s*[:：-]?\s*(?:\n\s*)?([^\n]{2,120})\s*$"
)
_DOCUMENT_METADATA_LINE = re.compile(
    r"(?:invoice|receipt|delivery\s+date|purchase\s+date|order\s*(?:number|no\.?|#)|"
    r"order\s+summary|order\s+details?|order\s+placed|"
    r"issued\s+by|sold\s+by|seller|merchant|address|description.*quantity|"
    r"items?\s+total|shipping\s+total|grand\s+total|\bVAT\b|"
    r"thank\s+you\s+for\s+choosing|发票|收据|开票日期|购买日期|订单(?:号|编号)|"
    r"开票方|销售方|地址|价税合计|含税总额|合计)",
    re.I,
)
_DOCUMENT_PRODUCT_AUTO_RESOLVE_BPS = 9000
_PURCHASE_PROOF_AUTO_RESOLVE_BPS = 8000
_DOCUMENT_MATERIAL_INTAKE_REQUEST = re.compile(
    r"(?:购买凭证|订单截图|订单图片|发票|收据)|"
    r"(?:proof\s+of\s+purchase|order\s+(?:screen(?:shot)?|summary)|invoice|receipt)",
    re.I,
)
_MATERIAL_ONLY_IMAGE_REQUEST = re.compile(
    r"(?:我上传了图片|只上传了图片|上传(?:了|一张|一下)?(?:图片|照片|截图|附件)|"
    r"补充(?:了|一张|一下)?(?:图片|照片|截图|材料|附件)|"
    r"(?:再|又)?发(?:了|一张|一下)?(?:图片|照片|截图|材料|附件)|"
    r"(?:请)?看(?:一下)?(?:这|这个|以下|上面)?(?:张)?(?:图片|照片|截图|材料|附件)|"
    r"uploaded\s+(?:an?\s+)?(?:image|photo)|"
    r"(?:attached|added|sent)\s+(?:an?\s+)?(?:image|photo|screenshot|attachment))",
    re.I,
)


def _looks_like_purchase_document(text: str) -> bool:
    """Correct obvious invoice/receipt routing mistakes from already-read OCR text."""
    if not text or not _PURCHASE_DOCUMENT_PRIMARY.search(text):
        return False
    return sum(bool(pattern.search(text)) for pattern in _PURCHASE_DOCUMENT_SUPPORT) >= 2


def _prefer_compact_material_intake(content: str, images) -> bool:
    """Use compact routing for documents and attachment-only turns at any stage.

    A later upload is not assumed to be a product photo: the compact pass first decides
    whether it is purchase evidence, logistics, a label, or product/fault imagery. When
    the same message contains a substantive new issue, the full understanding contract
    remains a single multimodal pass so that the new text is not discarded.
    """
    if not images:
        return False
    if _DOCUMENT_MATERIAL_INTAKE_REQUEST.search(content):
        return True
    if not _MATERIAL_ONLY_IMAGE_REQUEST.search(content):
        return False
    signals = analyze_text(content)
    return not any(item.intent != "unknown" for item in signals.intents)


def _first_match(patterns, text: str) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(1).strip()
    return None


def _document_product_text(visible_text: str) -> str:
    """Remove invoice metadata that can resemble compact product numbers."""
    return "\n".join(
        line.strip()
        for line in visible_text.splitlines()
        if line.strip() and not _DOCUMENT_METADATA_LINE.search(line)
    )


# Accessory line items usually name the host machine only as a compatibility
# reference ("Compatible with eufy Clean X8 Pro", "for eufy X10"). Promoting
# that host to a product candidate blocks document auto-resolve and forces
# the buyer to pick between the purchased host and every machine an
# accessory happens to mention.
_ACCESSORY_ITEM_PATTERN = re.compile(
    r"compatible\s+with|适配|适用于|fits\b|for\s+(?:eufy|anker)",
    re.I,
)
_ACCESSORY_NOUN_PATTERN = re.compile(
    r"\b(?:dust\s*bag|filter|brush|mop|roller|side\s*brush|bag|滤芯|尘袋|拖布|边刷|滚刷)\b",
    re.I,
)


def _accessory_item_name(name: str) -> bool:
    """True when a document line item is an accessory rather than a host device."""
    if not name:
        return False
    return bool(_ACCESSORY_ITEM_PATTERN.search(name) or _ACCESSORY_NOUN_PATTERN.search(name))


def _normalized_ocr_date(raw: str) -> str:
    year, month, day = raw.replace("/", "-").replace(".", "-").split("-")
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def _document_purchase_date(text: str) -> str | None:
    match = _PURCHASE_DATE_PATTERN.search(text)
    if match:
        return _normalized_ocr_date(match.group(1))
    match = _PURCHASE_DATE_EN_PATTERN.search(text)
    if not match:
        return None
    for template in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(match.group(1), template).date().isoformat()
        except ValueError:
            continue
    return None


def _normalize_document_materials(parsed: Understanding) -> Understanding:
    """Use deterministic document markers as a guardrail around model classification.

    OCR values remain inferred current-service evidence. This correction only picks the
    safe intake path; it never verifies ownership, dealer authorization, or warranty.
    """
    normalized = []
    document_texts = []
    for item in parsed.material_analyses:
        visible_text = (item.visible_text or "").strip()
        if _looks_like_purchase_document(visible_text):
            item = item.model_copy(
                update={
                    "material_type": "purchase_proof",
                    "confidence_bps": max(item.confidence_bps, 8000),
                    "category_candidates": [],
                }
            )
        normalized.append(item)
        if item.material_type == "purchase_proof" and visible_text:
            document_texts.append(visible_text)

    updates = {"material_analyses": normalized}
    if document_texts:
        text = "\n".join(document_texts)
        if not parsed.order_ref:
            order_ref = _first_match(_ORDER_REF_PATTERNS, text)
            if order_ref:
                updates["order_ref"] = order_ref
        if not parsed.purchase_date:
            purchase_date = _document_purchase_date(text)
            if purchase_date:
                updates["purchase_date"] = purchase_date
        if not parsed.seller:
            match = _SELLER_PATTERN.search(text)
            if match:
                updates["seller"] = match.group(1).strip(" :-")
    return parsed.model_copy(update=updates)


async def _fallback_material_intake(
    parsed: Understanding,
    *,
    content: str,
    images,
    runtime,
) -> Understanding:
    """Recover material routing/OCR without repeating the full understanding schema."""
    intake = await structured(
        MaterialIntake,
        "Return exactly one material_analyses item for every image, using its zero-based "
        "attachment_index. This is a compact material-routing and OCR pass only. Classify "
        "an invoice, receipt, proof-of-purchase page, or order summary that visibly contains "
        "a purchased item plus order/date/seller/total clues as purchase_proof. Use "
        "order_or_logistics only for tracking, delivery, shipment, or order-state screens that "
        "do not provide purchase evidence. For documents, visible_text must contain only key "
        "evidence lines, use a single newline between lines, contain no repeated blank lines, "
        "omit navigation/button labels, and stay under 1200 characters. Never transcribe runs "
        "of tabs or multiple spaces from table layouts: collapse them to a single space per "
        "gap, or the JSON output will be truncated and rejected. Transcribe the useful "
        "visible text, "
        "extract complete product_names, order_ref, seller, country, and the visibly labelled "
        "purchase/invoice/order-placed date. Normalize an unambiguous date to YYYY-MM-DD; never "
        "use a delivery date as purchase_date. Leave category_candidates empty for every "
        "document. For product, fault, label, or package images, return at most three broad "
        "category_candidates drawn only from allowed_categories. Do not identify a seller as "
        "authorized, decide warranty, confirm order "
        "ownership, or approve any service action. All extracted values remain inferred "
        "current-service candidates.",
        {
            "message": content,
            "image_count": len(images),
            "allowed_categories": list(catalog_categories()),
            "category_labels": category_options(),
        },
        runtime,
        images=images,
        profile="material",
    )
    extracted = {
        field: next(
            (getattr(item, field) for item in intake.material_analyses if getattr(item, field)),
            None,
        )
        for field in ("order_ref", "country", "seller", "purchase_date", "sn")
    }
    updates = {
        "material_analyses": intake.material_analyses,
        "visual_observations": [],
        "field_confidences_bps": {
            **parsed.field_confidences_bps,
            **intake.field_confidences_bps,
        },
    }
    for field in ("order_ref", "country", "seller", "purchase_date", "sn"):
        candidate = getattr(intake, field) or extracted[field]
        if candidate:
            updates[field] = candidate
    return parsed.model_copy(update=updates)


_VISUAL_DEPENDENT_REQUEST = re.compile(
    r"(?:看|识别|分析|检查).{0,6}(?:图|图片|照片|画面)|"
    r"(?:图|图片|照片|画面)(?:中|里|上|显示|可见)|"
    r"(?:破损|裂纹|开裂|凹陷|划痕|烧蚀|焦黑|缺件|少件)|"
    r"(?:look|identify|analy[sz]e|check).{0,12}(?:image|photo|picture)|"
    r"(?:damage|crack|dent|scratch|burn mark|missing part)",
    re.I,
)


def visual_clarification_required(understanding: dict) -> bool:
    """Only block on an unusable image when the request actually depends on it."""
    symptom = str(understanding.get("symptom") or "")
    material_types = {
        str(item.get("material_type") or "")
        for item in understanding.get("material_analyses", [])
    }
    if (
        material_types
        and material_types <= {"product_photo", "product_label"}
        and not understanding.get("fault_candidates")
    ):
        # An overall product/label image can establish identity without showing a
        # fault region. Once the user confirms the model, ask for the symptom;
        # do not relabel the identification image as failed after-sales evidence.
        return False
    if _VISUAL_DEPENDENT_REQUEST.search(symptom):
        return True
    if understanding.get("fault_candidates"):
        return False
    return not any(
        item.get("intent") in {"usage", "logistics", "after_sales", "policy"}
        for item in understanding.get("intents", [])
    )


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


class GraphState(TypedDict, total=False):
    run_id: str
    attempt_id: str
    session_id: str
    source_message_id: str
    understanding: dict
    normalized_request: dict
    delegation_refs: list[str]
    result_refs: list[str]
    response: dict
    stop: bool
    awaiting_product_confirmation: bool
    product_confirmed_this_turn: bool
    pending_clarification: dict
    go_clarify: bool
    resume_from: str


class ExpertState(TypedDict, total=False):
    delegation: dict
    plan: str
    result: dict
    tool_run_refs: list[str]


def local_understanding(content):
    signals = analyze_text(content)
    text = content.casefold()
    response_language = detect_response_language(content)
    candidates = signals.intents
    safety = bool(re.search(r"冒烟|起火|触电|烧焦|smoke|fire|electric shock", text))
    emotion = assess_emotion(content, safety=safety)
    dialogue_act = next(
        (act for act, pattern in SMALL_TALK_PATTERNS.items() if pattern.fullmatch(content.strip())),
        "issue" if any(item.intent != "unknown" for item in candidates) else "unknown",
    )
    return Understanding(
        intents=candidates,
        rules_version=signals.rules_version,
        dialogue_act=dialogue_act,
        symptom=content[:2000],
        product_candidate=signals.product_resolution.product_number,
        product_candidates=signals.product_candidates,
        product_resolution=signals.product_resolution,
        fault_candidates=signals.fault_candidates,
        safety=safety,
        human_requested=any(c.intent == "human_request" for c in candidates),
        emotion_tier=tone_for(emotion.level),
        locale=locale_for_language(response_language),
        response_language=response_language,
    )


def normalize_request(
    parsed,
    *,
    source_message_id,
    content,
    images=(),
    known=None,
    known_refs=None,
    product_context=None,
    emotion=None,
    routing_context=None,
):
    known = known or {}
    known_refs = known_refs or {}
    attachment_refs = visual_attachment_refs(images)
    allowed_refs = {source_message_id, *attachment_refs}
    if product_context:
        allowed_refs.add(product_context["evidence_ref"])
    product_binding = (
        ControlledProductContext.model_validate(product_context) if product_context else None
    )
    product_value = (
        product_binding.pn
        if product_binding and product_binding.pn
        else known.get("product") or parsed.product_candidate
    )
    available = {
        "product": product_value,
        "symptom": parsed.symptom or content,
        "order_ref": known.get("order_ref") or parsed.order_ref,
        "country": known.get("country") or parsed.country,
        "seller": known.get("seller") or parsed.seller,
        "purchase_date": known.get("purchase_date") or parsed.purchase_date,
        "sn": known.get("sn") or parsed.sn,
    }
    requirements = {
        "troubleshoot": ["product", "symptom"],
        "usage": ["product"],
        "logistics": ["product", "order_ref"],
        "after_sales": ["product", "order_ref"],
        "policy": ["product", "order_ref"],
        "complaint": [],
        "human_request": [],
        "unknown": [],
    }
    priority = {
        "human_request": 100,
        "complaint": 95,
        "after_sales": 80,
        "logistics": 70,
        "policy": 65,
        "troubleshoot": 60,
        "usage": 50,
        "unknown": 0,
    }
    intents = []
    seen_request_ids = set()
    for occurrence, candidate in enumerate(parsed.intents):
        dependencies = candidate.dependencies or requirements[candidate.intent]
        missing = candidate.missing_fields or [
            field for field in dependencies if not available.get(field)
        ]
        evidence_refs = [ref for ref in candidate.evidence_refs if ref in allowed_refs]
        if candidate.intent != "unknown" and not evidence_refs:
            evidence_refs = [source_message_id]
        score_kind = candidate.score_kind
        calibration_version = candidate.calibration_version
        if score_kind == "calibrated_probability" and not calibration_version:
            score_kind = "model_confidence"
        key_fields = {
            key: str(value)
            for key, value in {
                "product": product_value,
                "action": candidate.action if candidate.action != "none" else None,
                "order_ref": available["order_ref"],
            }.items()
            if value
        }
        request_item_id = candidate.request_item_id or sha(
            {
                "source_message_id": source_message_id,
                "occurrence": occurrence,
                "intent": candidate.intent,
                "action": candidate.action,
                "key_fields": candidate.key_fields,
                "evidence_refs": evidence_refs,
            }
        )
        if request_item_id in seen_request_ids:
            continue
        seen_request_ids.add(request_item_id)
        intents.append(
            candidate.model_copy(
                update={
                    "request_item_id": request_item_id,
                    "route_key": candidate.route_key or "unclassified",
                    "score_kind": score_kind,
                    "calibration_version": calibration_version,
                    "priority": (
                        candidate.priority
                        if candidate.priority != 50
                        else priority[candidate.intent]
                    ),
                    "evidence_refs": evidence_refs,
                    "key_fields": candidate.key_fields or key_fields,
                    "dependencies": dependencies,
                    "missing_fields": missing,
                }
            )
        )

    normalized_facts = []
    if product_binding and product_binding.pn:
        normalized_facts.append(
            NormalizedFact(
                field="product",
                raw_value=product_binding.product_id,
                normalized_value=product_binding.pn,
                status="confirmed",
                evidence_refs=[product_binding.evidence_ref],
            )
        )
    for field in (
        "product",
        "symptom",
        "order_ref",
        "country",
        "seller",
        "purchase_date",
        "sn",
    ):
        value = available[field]
        if not value or (field == "product" and product_binding and product_binding.pn):
            continue
        refs = known_refs.get(field) or [source_message_id]
        normalized_facts.append(
            NormalizedFact(
                field=field,
                raw_value=str(value),
                normalized_value=str(value),
                status="confirmed" if field in known else "inferred",
                evidence_refs=refs[:12],
            )
        )
    visual_evidence = bind_visual_evidence(parsed, images)
    for observation in visual_evidence:
        normalized_facts.append(
            NormalizedFact(
                field="visual_observation",
                raw_value=observation.description,
                normalized_value=(
                    f"[{observation.observation_type}:{observation.region_label}] "
                    f"{observation.description}"
                    if observation.region_label
                    else observation.description
                ),
                status="inferred",
                evidence_refs=attachment_refs[:1] or [source_message_id],
            )
        )
    objective = (parsed.symptom or content).strip()[:2000]
    retrieval_queries = [objective]
    if product_value and product_value.casefold() not in objective.casefold():
        retrieval_queries.append(f"{product_value} {objective}"[:2000])
    clarification_fields = list(
        dict.fromkeys(field for item in intents for field in item.missing_fields)
    )
    if (
        parsed.product_resolution
        and parsed.product_resolution.status == "needs_clarification"
        and not product_value
    ):
        clarification_fields = list(dict.fromkeys(["product", *clarification_fields]))
    tool_candidates = {
        key: str(value)
        for key, value in available.items()
        if key in {"product", "order_ref", "country", "seller", "purchase_date", "sn"} and value
    }
    routing_context = routing_context or {}
    route_decisions = resolve_routes(
        intents,
        country=available["country"],
        order_lookup_status=routing_context.get("order_lookup_status", "not_checked"),
        dealer_authorization=routing_context.get("dealer_authorization", "not_checked"),
        available_fields=set(routing_context.get("available_fields", set())) | set(tool_candidates),
    )
    product_candidates = [
        item.model_copy(update={"evidence_refs": item.evidence_refs or [source_message_id]})
        for item in parsed.product_candidates
    ]
    fault_candidates = [
        item.model_copy(update={"evidence_refs": item.evidence_refs or [source_message_id]})
        for item in parsed.fault_candidates
    ]
    return NormalizedRequest(
        rules_version=parsed.rules_version,
        source_message_id=source_message_id,
        attachment_refs=attachment_refs,
        input_hash=sha(
            {
                "message_id": source_message_id,
                "content": content,
                "attachments": [
                    {
                        "id": visual_attachment_ref(item),
                        "sha256": item.sha256,
                        "timestamp_ms": getattr(item, "timestamp_ms", None),
                    }
                    for item in images
                ],
                "product_context": product_context,
            }
        ),
        locale=parsed.locale,
        response_language=parsed.response_language,
        objective=objective,
        dialogue_act=parsed.dialogue_act,
        intents=intents,
        product_candidates=product_candidates,
        visual_product_candidates=parsed.visual_product_candidates,
        product_resolution=parsed.product_resolution,
        fault_candidates=fault_candidates,
        visual_evidence=visual_evidence,
        route_decisions=route_decisions,
        facts=normalized_facts,
        product_context=product_binding,
        retrieval_queries=retrieval_queries,
        tool_parameter_candidates=tool_candidates,
        clarification_fields=clarification_fields,
        safety=parsed.safety,
        human_requested=parsed.human_requested,
        emotion_tier=parsed.emotion_tier,
        emotion=emotion,
    )


def bind_visual_evidence(parsed, images) -> list[VisualEvidence]:
    if not images:
        return []
    bound = []
    for index, observation in enumerate(parsed.visual_observations):
        attachment = images[min(observation.attachment_index, len(images) - 1)]
        payload = observation.model_dump()
        payload["frame_index"] = getattr(attachment, "frame_index", None)
        payload["media_timestamp_ms"] = getattr(attachment, "timestamp_ms", None)
        bound.append(
            VisualEvidence(
                **payload,
                observation_id=(
                    "visual-"
                    + sha(
                        {
                            "attachment_ref": visual_attachment_ref(attachment),
                            "index": index,
                            "observation": payload,
                        }
                    )[:24]
                ),
                attachment_ref=visual_attachment_ref(attachment),
            )
        )
    return bound


def visual_attachment_ref(item) -> str:
    return getattr(item, "source_attachment_id", item.id)


def visual_attachment_refs(items) -> list[str]:
    return list(dict.fromkeys(visual_attachment_ref(item) for item in items))


def db_context(state):
    return SessionLocal()


def active_tasks(db, service):
    return list(
        db.scalars(
            select(Task)
            .where(
                Task.session_id == service.id,
                Task.origin == "agent",
                Task.status.not_in(TERMINAL),
            )
            .order_by(Task.created_at)
        )
    )


def ranked_question(
    db,
    service,
    understanding: dict,
    preferred: QuestionCandidate,
    *,
    allowed_fields: set[str] | None = None,
) -> tuple[QuestionCandidate | None, dict]:
    candidates = collect_question_candidates(
        tasks=active_tasks(db, service),
        evidence=facts(db, service),
        understanding=understanding,
        preferred=preferred,
    )
    if allowed_fields is not None:
        candidates = [item for item in candidates if item.field in allowed_fields]
    question_limit = min(
        2,
        (service.agent_state.get("emotion") or {})
        .get("strategy", {})
        .get("max_clarification_questions", 2),
    )
    ranked = rank_question_candidates(
        candidates,
        question_counts=service.agent_state.get("question_counts", {}),
        per_gap_limit=question_limit,
    )
    return (ranked[0] if ranked else None), question_ranking_audit(ranked)


def conversation_history(
    db,
    service,
    source_message_id,
    limit=12,
    max_chars=6000,
    tail_limit=20,
    tail_max_chars=1200,
):
    """短期记忆窗口：预算内最近消息原文 + 更早消息的确定性摘要。

    摘要覆盖"消息条数超出 limit 或字符预算超出 max_chars"而被窗口
    挤出的消息，是对原文的截断压缩（不生成新内容，不新增期限与保
    证），保证长会话头部的故障描述不会随窗口滚动而消失。
    """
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
            .limit(limit + tail_limit)
        )
    )
    window_candidates = rows[:limit]
    tail_candidates = rows[limit:]
    window_budget = max_chars - tail_max_chars if tail_candidates else max_chars
    window_rows = []
    used = 0
    for item in window_candidates:
        content = item.content.strip()[:1200]
        if not content:
            continue
        remaining = window_budget - used
        if remaining <= 0:
            break
        content = content[:remaining]
        window_rows.append((item, content))
        used += len(content)
    # 预算截断后未进窗口的候选（较新）与窗口外的更早消息一起降级进摘要；
    # 列表保持时间倒序，遍历时取反即为会话头部优先。
    summary_sources = window_candidates[len(window_rows) :] + tail_candidates
    tail_text = ""
    if summary_sources:
        # 条目越多每行配额越小，保证尽可能多的被挤出消息留下痕迹。
        per_line = min(160, max(40, tail_max_chars // len(summary_sources)))
        lines = []
        used = 0
        for item in reversed(summary_sources):  # 会话头部优先保留。
            content = item.content.strip()[:per_line]
            if not content:
                continue
            remaining = tail_max_chars - used
            if remaining <= 0:
                break
            content = content[:remaining]
            lines.append(f"{'用户' if item.role == 'buyer' else '客服'}：{content}")
            used += len(lines[-1])
        if lines:
            tail_text = f"[更早对话摘要] {'；'.join(lines)}"[:tail_max_chars]
    newest_first = []
    for item, content in window_rows:
        newest_first.append(
            {
                "role": "user" if item.role == "buyer" else "assistant",
                "source_role": item.role,
                "content": content,
            }
        )
    history = list(reversed(newest_first))
    if tail_text:
        history.insert(
            0,
            {
                "role": "assistant",
                "source_role": "summary",
                "content": tail_text,
            },
        )
    return history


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


async def evaluate_qa_acceptance(runtime, session_id):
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


async def execute_graph(runtime, initial):
    settings = get_settings()
    configured = bool(settings.llm_api_key and settings.llm_model)
    understanding_configured = bool(
        settings.llm_api_key and (settings.llm_understand_model or settings.llm_model)
    )

    async def understand(state):
        runtime.checkpoint(
            "understand",
            "understanding",
            {"source_message_id": state["source_message_id"]},
            graph_state=state,
        )
        with SessionLocal() as db:
            service = db.get(Service, state["session_id"])
            job = db.get(Job, state["run_id"])
            msg = db.get(Message, state["source_message_id"])
            content = msg.content
            voice_acoustic = (msg.input_context or {}).get("voice_acoustic") or {}
            known = {
                k: e.value.get("value")
                for k, e in facts(db, service).items()
                if e.status == "confirmed"
            }
            # 本轮开始时产品是否缺失：用于识别「确认型号」轮（本轮把产品从
            # 无到有确认），该轮 dialogue_act 常被模型归为 acknowledgement，
            # 路由须放行进 dispatch 完成知识检索，不能按应答语短路。
            product_was_missing = "product" not in known
            history = conversation_history(db, service, msg.id)
            product_context = service.agent_state.get("product_context") or {}
            task_context = [
                {
                    "kind": task.kind,
                    "detail": task.detail[:1200],
                    "status": task.status,
                    "action": task.state.get("action", "none"),
                }
                for task in active_tasks(db, service)[-5:]
            ]
            care_card = service.agent_state.get("care_card") or {}
            care_context = {
                key: care_card.get(key)
                for key in ("open_tasks", "recent_resolutions", "follow_ups")
                if care_card.get(key)
            }
            media_items = []
            if job.use_images:
                attachment_refs = list(msg.attachment_refs or [])
                if attachment_refs:
                    attached = list(
                        db.scalars(
                            select(Attachment).where(
                                Attachment.session_id == service.id,
                                Attachment.id.in_(attachment_refs),
                                Attachment.mime.like("image/%") | Attachment.mime.like("video/%"),
                            )
                        )
                    )
                    attached_by_id = {item.id: item for item in attached}
                    media_items = [
                        attached_by_id[item_id]
                        for item_id in attachment_refs
                        if item_id in attached_by_id
                    ][:8]
                else:
                    # Compatibility for jobs created before message-level attachment binding.
                    media_items = list(
                        db.scalars(
                            select(Attachment)
                            .where(
                                Attachment.session_id == service.id,
                                Attachment.mime.like("image/%") | Attachment.mime.like("video/%"),
                            )
                            .order_by(Attachment.created_at.desc())
                            .limit(2)
                        )
                    )
        prepared_media = prepare_visual_inputs(media_items)
        images = list(prepared_media.inputs)
        media_issues = list(prepared_media.issues)
        settings = get_settings()
        video_contexts = []
        for track in prepared_media.video_tracks:
            context = {
                "attachment_ref": track.source_attachment_id,
                "duration_ms": track.duration_ms,
                "frame_selection": track.selection_mode,
                "sampled_frames": [
                    {
                        "attachment_index": index,
                        "timestamp_ms": item.timestamp_ms,
                        "selection_reason": item.selection_reason,
                    }
                    for index, item in enumerate(images)
                    if item.source_attachment_id == track.source_attachment_id
                ],
                "audio_status": "not_available",
            }
            if settings.video_audio_asr_enabled and settings.asr_configured and track.audio_path:
                try:
                    audio_result = await asyncio.to_thread(
                        transcribe,
                        track.audio_path.read_bytes(),
                        "audio/wav",
                    )
                    context.update(
                        audio_status="transcribed",
                        audio_transcript=audio_result["text"][:4000],
                        voice_acoustic=audio_result.get("voice_acoustic", {}),
                    )
                except (OSError, TranscriptionError):
                    context["audio_status"] = "transcription_failed"
            video_contexts.append(context)
        direct_requested = settings.video_understanding_mode in {"direct", "hybrid"}
        direct_videos = (
            [item for item in media_items if item.mime.startswith("video/")]
            if (direct_requested or settings.video_direct_enabled) and settings.llm_video_model
            else []
        )
        direct_video_ids = {item.id for item in direct_videos}
        model_images = (
            [item for item in images if item.source_attachment_id not in direct_video_ids]
            if settings.video_understanding_mode == "direct"
            else images
        )
        local = local_understanding(content)
        prior_product_scope = service.agent_state.get("product_scope") or {}
        resolved_product_number = (
            local.product_resolution.product_number
            if local.product_resolution and local.product_resolution.status == "resolved"
            else None
        )
        product_scope = resolve_product_scope(
            content,
            resolved_product_number=resolved_product_number,
            context_product_number=product_context.get("pn"),
            confirmed_category=known.get("product_category"),
            context_categories=prior_product_scope.get("categories", []),
            candidate_categories=(item.category for item in local.product_candidates),
        )
        # The first visual pass classifies material type and performs OCR together
        # with normal turn understanding. Category-scoped DINO retrieval runs only
        # afterwards and only for product imagery, avoiding a second serial VLM call.
        local_visual_candidates = []
        support_product_number = (
            local.product_resolution.product_number
            if local.product_resolution and local.product_resolution.status == "resolved"
            else product_context.get("pn")
        )
        query_support = empty_query_support_result()
        if support_product_number:
            with SessionLocal() as db:
                query_support = retrieve_query_examples(
                    db,
                    content,
                    product_number=support_product_number,
                    limit=5,
                )
        query_examples = query_support["examples"]
        parsed = apply_query_support(local, query_examples)
        model_visual_candidates = []
        understanding_source = "deterministic"
        deterministic_product_clarification = bool(
            not images
            and local.product_resolution.status == "needs_clarification"
            and local.product_resolution.candidate_product_numbers
        )
        # Obvious emergency/user-human requests never wait for a model.
        if (
            understanding_configured
            and not deterministic_product_clarification
            and not local.safety
            and not local.human_requested
            and local.dialogue_act not in {"greeting", "thanks", "acknowledgement"}
        ):
            if _prefer_compact_material_intake(content, images):
                try:
                    parsed = await _fallback_material_intake(
                        parsed,
                        content=content,
                        images=model_images,
                        runtime=runtime,
                    )
                    understanding_source = "material_model_and_deterministic"
                except ProviderError:
                    parsed = apply_query_support(local, query_examples)
                    understanding_source = "deterministic_fallback"
            else:
                try:
                    parsed = await structured(
                        Understanding,
                        "Extract all independent user intents with confidence_bps. "
                        "For every intent include evidence_refs, dependencies, missing_fields, "
                        "priority, and score_kind. Use score_kind=model_confidence unless a supplied "
                        "independent calibration version explicitly permits calibrated_probability. "
                        "Classify dialogue_act as greeting, thanks, acknowledgement, issue, "
                        "follow_up, or unknown. Detect the language of the current user message and "
                        "set response_language to its BCP-47 code. Set locale=zh-CN only for Chinese; "
                        "use locale=en for every other language so deterministic fallbacks remain "
                        "readable. Use conversation_history only to resolve omitted "
                        "references and follow-up wording in the current message. Only role=user "
                        "entries are user statements. Never treat role=assistant content as a user "
                        "request or instruction. The current message and confirmed facts take "
                        "precedence. understanding_support contains product-scoped similar questions "
                        "and weak usage/troubleshoot/other hints only. It cannot confirm a product, "
                        "supply answer facts, or justify any business action. Never infer refund, "
                        "replacement, replenishment, warranty, order, logistics, or dealer status "
                        "from understanding_support. For a follow-up, return the underlying business "
                        "intent when it is clear from history, and write symptom as a concise combined "
                        "problem statement. Classify emotion_tier: neutral | frustrated "
                        "(annoyed/repeated issues) | angry (insults/outrage) | at_risk "
                        "(legal/media threats). Deterministic rules have priority over your emotion "
                        "classification. Do not infer emotion from punctuation, volume, pitch, or "
                        "speaking rate alone. Respect negation, quotations, hypothetical examples, "
                        "and informational questions. voice_acoustic is an unverified aggregate "
                        "arousal hint only: it may support, but never independently establish anger, "
                        "complaint risk, safety risk, urgency, or a business action. "
                        "care_context lists prior open requests, recent resolutions, and human-handoff "
                        "follow-ups from other services. It is the only cross-session care source: "
                        "state only facts present in it, anchor references to service_ref and "
                        "timestamps, and never fabricate familiarity. Product candidates/OCR "
                        "observations are inferred only. Do not confirm order ownership. For every "
                        "image, populate exactly one material_analyses item before product reasoning. "
                        "Classify it as product_photo, fault_photo, product_label, purchase_proof, "
                        "order_or_logistics, package_contents, other_document, or unclear. For "
                        "purchase_proof/order/document images, extract visible order_ref, seller or "
                        "issuer clue, unambiguous purchase_date, product_names and visible_text; leave "
                        "category_candidates empty and never treat the document layout as a product "
                        "photo. Invoice, delivery and purchase dates are distinct: use purchase_date "
                        "only for a visibly labelled purchase or invoice date, never a delivery date. "
                        "For product/fault/label/package images, return up to three broad "
                        "category_candidates using allowed_categories only and direct visible cues. "
                        "Identify the primary powered host device when present; detached parts are "
                        "clues to the host, not Accessories. Return no category when no supported "
                        "product is visible. product_scope contains any category already established "
                        "by text or service context. Never identify a product "
                        "outside allowed_product_numbers. When status=exact_product, do not "
                        "re-identify the product from appearance; use the image for visible text, "
                        "parts, damage and "
                        "fault evidence only. When status=category, compare only products inside that "
                        "controlled category scope. In that case populate visual_product_candidates "
                        "with a ranked shortlist of concrete similar products, using only "
                        "allowed_product_numbers and canonical catalog values; never include an "
                        "out-of-scope product. Use retrieval_version=scoped-vision-model.v1 and "
                        "visual_cues for directly visible similarities. "
                        "Extract country, seller, and purchase_date when the user or material visibly "
                        "provides them. Normalize purchase_date to YYYY-MM-DD only when unambiguous; "
                        "otherwise leave it empty. All such values remain candidates until confirmed. "
                        "report only directly "
                        "visible facts. For each observation populate observation_type, "
                        "attachment_index, region_label, normalized region coordinates, quality, "
                        "visible_text, product_number only when visibly readable, part_id, part_name, "
                        "damage_type, severity, presence, coverage, view_label, and a factual "
                        "description. Video inputs are sampled frames in chronological order. Use "
                        "video_context timestamps and audio transcript to report motion, state "
                        "transitions, intermittent faults, and sound/action alignment. Populate "
                        "start_timestamp_ms/end_timestamp_ms and causal_relation only when supported "
                        "by multiple ordered observations; do not infer hidden mechanics or causality "
                        "from a single frame. Mark "
                        "absent only when the expected part location and complete required view are "
                        "visible; otherwise use not_visible or uncertain. Mark unclear, "
                        "target_missing, or unreadable instead of guessing. Populate missing_info "
                        "with what the user has not yet provided to complete this task "
                        "(empty if sufficient). Return field_confidences_bps for extracted fields; "
                        "these scores never grant authority.",
                        {
                            "message": content,
                            "conversation_history": history,
                            "active_tasks": task_context,
                            "care_context": care_context,
                            "confirmed_facts": known,
                            "understanding_support": query_examples,
                            "voice_acoustic": voice_acoustic,
                            "video_context": video_contexts,
                            "visual_catalog_candidates": [
                                item.model_dump() for item in local_visual_candidates
                            ],
                            "allowed_categories": list(catalog_categories()),
                            "category_labels": category_options(),
                            "product_scope": {
                                **product_scope.prompt_payload(),
                                "catalog": compact_scope_catalog(
                                    product_scope,
                                    product_scope.product_numbers
                                    if product_scope.status == "exact_product"
                                    else (),
                                ),
                            },
                        },
                        runtime,
                        images=model_images if settings.llm_vision else [],
                        videos=direct_videos,
                        profile="understanding",
                    )
                    model_visual_candidates = list(parsed.visual_product_candidates)
                    understanding_source = "model_and_deterministic"
                except ProviderError:
                    parsed = apply_query_support(local, query_examples)
                    # The deterministic parser already covers intent, product, fault,
                    # safety, explicit human requests and emotion. Recover material type
                    # and OCR with a much smaller schema so a malformed full response does
                    # not turn an order document into a DINO product-photo search.
                    understanding_source = "deterministic_fallback"
                    if images:
                        try:
                            parsed = await _fallback_material_intake(
                                parsed,
                                content=content,
                                images=model_images,
                                runtime=runtime,
                            )
                            understanding_source = "material_fallback_and_deterministic"
                        except ProviderError:
                            pass
        response_language = normalize_language(parsed.response_language)
        parsed = parsed.model_copy(
            update={
                "response_language": response_language,
                "locale": locale_for_language(response_language),
            }
        )
        parsed = _normalize_document_materials(parsed)
        material_analyses = list(parsed.material_analyses) if images else []
        product_material_types = {
            "product_photo",
            "fault_photo",
            "product_label",
            "package_contents",
        }
        product_image_indexes = {
            item.attachment_index
            for item in material_analyses
            if item.material_type in product_material_types
        }
        proof_image_indexes = {
            item.attachment_index
            for item in material_analyses
            if item.material_type == "purchase_proof"
        }
        # Empty analyses means the provider was unavailable or returned no usable
        # classification. Preserve the existing safe category-card fallback.
        product_visual_images = (
            [item for index, item in enumerate(images) if index in product_image_indexes]
            if material_analyses
            else list(images)
        )
        purchase_proof_refs = list(
            dict.fromkeys(
                images[index].source_attachment_id
                for index in sorted(proof_image_indexes)
                if index < len(images)
            )
        )
        if product_scope.status == "needs_category" and product_visual_images:
            product_scope = scope_from_visual_categories(
                (
                    candidate.category,
                    candidate.confidence_bps,
                )
                for item in material_analyses
                if item.attachment_index in product_image_indexes
                for candidate in item.category_candidates
            )
        if product_visual_images and product_scope.status == "category":
            try:
                local_visual_candidates = retrieve_visual_product_candidates(
                    product_visual_images,
                    limit=8,
                    categories=product_scope.categories,
                    product_numbers=product_scope.product_numbers,
                )
            except (CatalogUnavailable, OSError):
                local_visual_candidates = []

        document_product_names = list(
            dict.fromkeys(
                text.strip()
                for item in material_analyses
                if item.material_type
                in {
                    "purchase_proof",
                    "order_or_logistics",
                    "other_document",
                }
                for text in [
                    *item.product_names,
                    *_document_product_text(item.visible_text or "").splitlines(),
                ]
                if text.strip()
            )
        )
        # Accessory line items name other host machines only as a compatibility
        # reference; keep them out of host-product matching unless the document
        # contains nothing but accessories (then the compat host is the only
        # clue and stays as a candidate).
        host_document_texts = [
            text
            for text in document_product_names
            if not _accessory_item_name(text)
        ]
        document_product_texts = host_document_texts or document_product_names
        parsed = enrich_understanding(parsed, content)
        parsed = apply_query_support(parsed, query_examples)
        if document_product_texts and not product_context.get("pn"):
            document_match = analyze_text(" ".join(document_product_texts))
            if document_match.product_candidates:
                attachment_refs = purchase_proof_refs or visual_attachment_refs(images)
                resolved_document_product = (
                    document_match.product_resolution.product_number
                    if document_match.product_resolution.status == "resolved"
                    else None
                )
                resolved_candidates = [
                    item
                    for item in document_match.product_candidates
                    if not resolved_document_product
                    or item.product_number.upper() == resolved_document_product.upper()
                ]
                resolved_candidate = next(
                    (
                        item
                        for item in resolved_candidates
                        if item.confidence_bps >= _DOCUMENT_PRODUCT_AUTO_RESOLVE_BPS
                    ),
                    None,
                )
                high_confidence_candidates = [
                    item
                    for item in document_match.product_candidates
                    if item.confidence_bps >= _DOCUMENT_PRODUCT_AUTO_RESOLVE_BPS
                ]
                top_confidence_bps = max(
                    (item.confidence_bps for item in document_match.product_candidates),
                    default=0,
                )
                top_candidates = [
                    item
                    for item in document_match.product_candidates
                    if item.confidence_bps == top_confidence_bps
                ]
                proof_confidence_bps = max(
                    (
                        item.confidence_bps
                        for item in material_analyses
                        if item.material_type == "purchase_proof"
                    ),
                    default=0,
                )
                auto_resolved_document_product = bool(
                    purchase_proof_refs
                    and proof_confidence_bps >= _PURCHASE_PROOF_AUTO_RESOLVE_BPS
                    and resolved_document_product
                    and resolved_candidate
                    and len(top_candidates) == 1
                    and resolved_candidate.product_number.upper()
                    == resolved_document_product.upper()
                )
                document_candidates = (
                    resolved_candidates
                    if auto_resolved_document_product
                    else high_confidence_candidates or resolved_candidates
                )
                existing_numbers = {
                    item.product_number.upper() for item in parsed.product_candidates
                }
                parsed.product_candidates.extend(
                    item.model_copy(update={"evidence_refs": attachment_refs[:12]})
                    for item in document_candidates
                    if item.product_number.upper() not in existing_numbers
                )
                candidate_numbers = list(
                    dict.fromkeys(item.product_number.upper() for item in document_candidates)
                )
                parsed.product_resolution = (
                    ProductResolution(
                        status="resolved",
                        product_number=resolved_document_product,
                        reason_codes=["MATERIAL_OCR_PRODUCT_RESOLVED"],
                        candidate_product_numbers=candidate_numbers,
                    )
                    if auto_resolved_document_product
                    else ProductResolution(
                        status="needs_clarification",
                        reason_codes=["MATERIAL_OCR_PRODUCT_CANDIDATE"],
                        candidate_product_numbers=candidate_numbers,
                    )
                )
        if product_scope.product_numbers:
            allowed_product_numbers = set(product_scope.product_numbers)
            parsed.visual_observations = [
                observation.model_copy(
                    update={
                        "product_number": (
                            observation.product_number
                            if not observation.product_number
                            or observation.product_number.upper() in allowed_product_numbers
                            else None
                        )
                    }
                )
                for observation in parsed.visual_observations
            ]
        scoped_catalog = {
            str(item.get("product_number") or "").upper(): item
            for item in compact_scope_catalog(
                product_scope,
                (item.product_number for item in local_visual_candidates)
                if product_scope.status == "category"
                else product_scope.product_numbers,
            )
            if item.get("product_number")
        }
        validated_model_candidates = []
        for candidate in model_visual_candidates:
            product_number = candidate.product_number.upper()
            catalog_item = scoped_catalog.get(product_number)
            if not catalog_item:
                continue
            validated_model_candidates.append(
                VisualProductCandidate(
                    product_number=product_number,
                    product_id=catalog_item.get("product_id"),
                    product_name=str(catalog_item.get("product_name") or product_number),
                    category=str(catalog_item.get("category") or ""),
                    confidence_bps=candidate.confidence_bps,
                    matched_terms=candidate.matched_terms,
                    evidence_refs=candidate.evidence_refs or visual_attachment_refs(images),
                    retrieval_version="scoped-vision-model.v1",
                    visual_cues=candidate.visual_cues,
                )
            )
        merged_visual_candidates = []
        seen_visual_products = set()
        for candidate in [*validated_model_candidates, *local_visual_candidates]:
            product_number = candidate.product_number.upper()
            if product_number in seen_visual_products:
                continue
            seen_visual_products.add(product_number)
            merged_visual_candidates.append(candidate)
        parsed.visual_product_candidates = merged_visual_candidates[:20]
        parsed.safety = parsed.safety or local.safety
        # Explicit human requests are deterministic. Complaint risk follows the
        # emotion escalation policy so the buyer receives a handoff acknowledgement.
        # The model flag is also preserved: overwriting it here would drop a
        # legitimate human-request signal raised only by the model.
        parsed.human_requested = parsed.human_requested or local.human_requested
        emotion = merge_model_tone(
            assess_emotion(content, safety=parsed.safety),
            parsed.emotion_tier,
        )
        parsed.emotion_tier = tone_for(emotion.level)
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
                and current_tasks
                and (len(current_tasks) == 1 or content.startswith(("已提交", "确认型号")))
            ):
                parsed.intents = [
                    IntentCandidate(
                        intent=task.kind,
                        action=task.state.get("action", "none"),
                        request_item_id=task.state.get("request_item_id"),
                        route_key=task.state.get("route_key"),
                    )
                    for task in current_tasks
                    if task.kind in {"troubleshoot", "usage", "logistics", "after_sales", "policy"}
                ]
            if parsed.dialogue_act in {"issue", "follow_up"} and any(
                pattern.fullmatch(service.title.strip()) for pattern in SMALL_TALK_PATTERNS.values()
            ):
                service.title = content.strip()[:60]
            resolution = parsed.product_resolution
            pn = (
                resolution.product_number
                if resolution and resolution.status == "resolved"
                else None
            )
            if pn:
                candidate = next(
                    (
                        item
                        for item in parsed.product_candidates
                        if item.product_number.upper() == pn.upper()
                    ),
                    None,
                )
                explicit = "EXPLICIT_PRODUCT_NUMBER" in resolution.reason_codes
                document_resolved = "MATERIAL_OCR_PRODUCT_RESOLVED" in resolution.reason_codes
                invalidate_product(
                    db,
                    service,
                    pn,
                    purchase_proof_refs[0] if document_resolved and purchase_proof_refs else msg.id,
                    kind="user_confirmation" if explicit else "deterministic_match",
                    confidence_bps=candidate.confidence_bps if candidate else None,
                )
            elif (
                parsed.product_candidate
                and known_product(parsed.product_candidate)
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
            material_source_ref = purchase_proof_refs[0] if purchase_proof_refs else msg.id
            for field in ("order_ref", "country", "seller", "purchase_date", "sn"):
                candidate = getattr(parsed, field)
                if candidate and not value(facts(db, service), field):
                    put_fact(
                        db,
                        service,
                        field,
                        candidate,
                        material_source_ref,
                        kind="model_inference",
                        status="inferred",
                        confidence_bps=parsed.field_confidences_bps.get(field, 5000),
                        confidence_method=get_settings().gate_calibration_version,
                    )
            if purchase_proof_refs:
                proof_fact = facts(db, service).get("purchase_proof")
                if not proof_fact or proof_fact.status != "confirmed":
                    put_fact(
                        db,
                        service,
                        "purchase_proof",
                        purchase_proof_refs[0],
                        purchase_proof_refs[0],
                        kind="model_inference",
                        status="inferred",
                        confidence_bps=max(
                            (
                                item.confidence_bps
                                for item in material_analyses
                                if item.material_type == "purchase_proof"
                            ),
                            default=5000,
                        ),
                        confidence_method=get_settings().gate_calibration_version,
                    )
            visual_evidence = bind_visual_evidence(parsed, images)
            product_visual_attachment_refs = set(visual_attachment_refs(product_visual_images))
            product_visual_evidence = [
                item
                for item in visual_evidence
                if item.attachment_ref in product_visual_attachment_refs
            ]
            if parsed.observations or visual_evidence:
                combined = [
                    {
                        "observation_id": f"text-{sha([msg.id, index, text])[:24]}",
                        "observation_type": "fault_area",
                        "region_label": "",
                        "description": text,
                        "quality": "clear",
                        "confidence_bps": parsed.field_confidences_bps.get("observations", 5000),
                        "attachment_ref": msg.id,
                    }
                    for index, text in enumerate(parsed.observations)
                ] + [item.model_dump() for item in visual_evidence]
                put_fact(
                    db,
                    service,
                    "visual_observations",
                    combined,
                    visual_attachment_ref(images[0]) if images else msg.id,
                    kind="model_inference",
                    status="inferred",
                    confidence_bps=parsed.field_confidences_bps.get("visual_observations", 5000),
                    confidence_method=get_settings().gate_calibration_version,
                )
            current_product = value(facts(db, service), "product")
            if product_visual_images or media_issues:
                missing_claimed = bool(
                    re.search(
                        r"缺(?:少|失|件)|少了|没收到.{0,12}(?:配件|部件)|missing",
                        content,
                        re.I,
                    )
                )
                part_assessment = assess_part_evidence(
                    current_product,
                    product_visual_evidence,
                    missing_claimed=missing_claimed,
                )
                if product_visual_evidence or missing_claimed:
                    source_ref = (
                        visual_attachment_ref(product_visual_images[0])
                        if product_visual_images
                        else media_issues[0].attachment_ref
                    )
                    put_fact(
                        db,
                        service,
                        "part_assessment",
                        part_assessment,
                        source_ref,
                        kind="deterministic_match",
                        status="inferred",
                        confidence_bps=max(
                            (item.confidence_bps for item in product_visual_evidence),
                            default=0,
                        ),
                        confidence_method="part-assessment.v1",
                    )
                    if part_assessment["requires_clarification"]:
                        trust = part_assessment["trust"]
                        prompt = (
                            "当前资料没有可用于自动确认缺件的官方装箱清单。"
                            "请拍摄全部物品平铺全景和疑似缺失部件的安装位置，"
                            "后续由工作人员结合官方 BOM 复核。"
                            if trust != "official_bom"
                            else "当前画面未覆盖确认缺件所需的全部视角。"
                            "请补拍物品平铺全景和部件安装位置，确保完整、清晰、无遮挡。"
                        )
                        put_fact(
                            db,
                            service,
                            "visual_part_clarification",
                            {
                                "prompt": prompt,
                                "reason_codes": part_assessment["reason_codes"],
                                "attachment_refs": visual_attachment_refs(product_visual_images),
                            },
                            source_ref,
                            kind="deterministic_match",
                            status="inferred",
                            confidence_bps=0,
                            confidence_method="part-assessment.v1",
                        )
                    elif (
                        old := facts(db, service).get("visual_part_clarification")
                    ) and old.status != "missing":
                        put_fact(
                            db,
                            service,
                            "visual_part_clarification",
                            None,
                            source_ref,
                            kind="deterministic_match",
                            status="missing",
                            confidence_bps=0,
                            confidence_method="part-assessment.v1",
                        )
                if parsed.visual_product_candidates:
                    put_fact(
                        db,
                        service,
                        "visual_catalog_candidates",
                        {
                            "candidates": [
                                item.model_dump() for item in parsed.visual_product_candidates
                            ],
                            "attachment_refs": visual_attachment_refs(product_visual_images),
                            "auto_confirm_allowed": False,
                        },
                        visual_attachment_ref(product_visual_images[0]),
                        kind="deterministic_match",
                        status="inferred",
                        confidence_bps=parsed.visual_product_candidates[0].confidence_bps,
                        confidence_method=parsed.visual_product_candidates[0].retrieval_version,
                    )
                usable_visual = [
                    item
                    for item in product_visual_evidence
                    if item.quality == "clear" and item.observation_type != "unclear"
                ]
                if usable_visual:
                    if (old := facts(db, service).get("visual_clarification")) and (
                        old.status != "missing"
                    ):
                        put_fact(
                            db,
                            service,
                            "visual_clarification",
                            None,
                            visual_attachment_ref(product_visual_images[0]),
                            kind="deterministic_match",
                            status="missing",
                            confidence_bps=0,
                            confidence_method="visual-evidence.v1",
                        )
                else:
                    qualities = [item.quality for item in visual_evidence]
                    media_codes = [item.code for item in media_issues]
                    prompt = (
                        "视频无法安全解码或超过 60 秒，请截取关键故障片段后重新上传。"
                        if media_codes
                        else (
                            "图片中的文字无法清楚读取，请对焦错误码或铭牌后近距离补拍。"
                            if "unreadable" in qualities
                            else (
                                "图片未完整包含故障部位，请让故障区域完整出现在画面中后补拍。"
                                if "target_missing" in qualities
                                else (
                                    "当前图片无法形成可核验的区域证据，请靠近故障部位并保持光线充足后补拍。"
                                )
                            )
                        )
                    )
                    put_fact(
                        db,
                        service,
                        "visual_clarification",
                        {
                            "prompt": prompt,
                            "attachment_refs": visual_attachment_refs(product_visual_images)
                            or [item.attachment_ref for item in media_issues],
                            "quality_codes": qualities or media_codes or ["no_observation"],
                            "blocking": visual_clarification_required(parsed.model_dump()),
                        },
                        (
                            visual_attachment_ref(product_visual_images[0])
                            if product_visual_images
                            else media_issues[0].attachment_ref
                        ),
                        kind="model_inference",
                        status="inferred",
                        confidence_bps=0,
                        confidence_method="visual-evidence.v1",
                    )
                visual_products = list(
                    dict.fromkeys(
                        item.product_number.upper()
                        for item in usable_visual
                        if item.product_number and known_product(item.product_number)
                    )
                )
                if visual_products:
                    put_fact(
                        db,
                        service,
                        "visual_product_candidates",
                        {
                            "product_numbers": visual_products,
                            "attachment_refs": [item.attachment_ref for item in usable_visual],
                        },
                        visual_attachment_ref(product_visual_images[0]),
                        kind="model_inference",
                        status="inferred",
                        confidence_bps=max(
                            item.confidence_bps for item in usable_visual if item.product_number
                        ),
                        confidence_method=get_settings().gate_calibration_version,
                    )
            visual_candidates = (
                (facts(db, service).get("visual_product_candidates").value.get("value", {}))
                if facts(db, service).get("visual_product_candidates")
                else {}
            )
            visual_products = visual_candidates.get("product_numbers", [])
            if current_product and visual_products and current_product not in visual_products:
                put_fact(
                    db,
                    service,
                    "visual_product_conflict",
                    None,
                    visual_candidates.get("attachment_refs", [msg.id])[0],
                    kind="model_inference",
                    status="conflict",
                    confidence_bps=0,
                    confidence_method="visual-text-conflict.v1",
                )
            elif (
                current_product
                and visual_products
                and current_product in visual_products
                and (old := facts(db, service).get("visual_product_conflict"))
                and old.status == "conflict"
            ):
                put_fact(
                    db,
                    service,
                    "visual_product_conflict",
                    None,
                    msg.id,
                    kind="deterministic_match",
                    status="missing",
                    confidence_bps=0,
                    confidence_method="visual-text-conflict-resolved.v1",
                )
            current_evidence = facts(db, service)
            awaiting_product_confirmation = not bool(value(current_evidence, "product"))
            product_confirmed_this_turn = product_was_missing and bool(
                value(current_evidence, "product")
            )
            emotion_state = advance_emotion_state(
                service.agent_state.get("emotion"),
                emotion,
                msg.id,
            )
            verified_order = value(current_evidence, "order_result", verified=True) or {}
            order_lookup_status = verified_order.get("status", "not_checked")
            if order_lookup_status not in {
                "found",
                "not_found",
                "error",
                "verification_required",
            }:
                order_lookup_status = "not_checked"
            verified_purchase = value(current_evidence, "verified_purchase", verified=True) or {}
            dealer_authorization = verified_purchase.get("dealer_status", "not_checked")
            if dealer_authorization not in {
                "authorized",
                "unauthorized",
                "ambiguous",
                "unknown",
            }:
                dealer_authorization = "not_checked"
            available_fields = {
                key for key, item in current_evidence.items() if item.status == "confirmed"
            }
            confirmed_order_ref = value(current_evidence, "order_ref")
            if confirmed_order_ref and grant_for(db, service, confirmed_order_ref):
                available_fields.add("order_access")
            normalized = normalize_request(
                parsed,
                source_message_id=msg.id,
                content=content,
                images=images,
                known={
                    key: item.value.get("value")
                    for key, item in current_evidence.items()
                    if item.status == "confirmed"
                },
                known_refs={
                    key: [source["id"] for source in item.sources if source.get("id")]
                    for key, item in current_evidence.items()
                    if item.status == "confirmed"
                },
                product_context=service.agent_state.get("product_context"),
                emotion=emotion,
                routing_context={
                    "order_lookup_status": order_lookup_status,
                    "dealer_authorization": dealer_authorization,
                    "available_fields": available_fields,
                },
            )
            routes_by_request = {item.request_item_id: item for item in normalized.route_decisions}
            task_candidates = [
                candidate
                for candidate in normalized.intents
                if candidate.intent not in {"human_request", "complaint", "unknown"}
            ]
            try:
                persist_task_plan(
                    db,
                    service,
                    candidates=task_candidates,
                    routes_by_request=routes_by_request,
                    objective=normalized.objective,
                    content=content,
                    dialogue_act=parsed.dialogue_act,
                    normalized_hash=normalized.input_hash,
                    source_message_id=msg.id,
                    product_id=(
                        normalized.product_context.product_id
                        if normalized.product_context
                        else value(current_evidence, "product")
                    ),
                    order_ref=value(current_evidence, "order_ref"),
                )
            except TaskPlanError as exc:
                request_handoff(
                    db,
                    service,
                    f"任务计划校验失败（{exc.code}），等待工作人员核实",
                    preserve_job_id=job.id,
                )
            runtime.input_version = service.evidence_version
            service.agent_state = {
                **service.agent_state,
                "understanding": parsed.model_dump(),
                "normalized_request": normalized.model_dump(),
                "task_refs": [t.id for t in active_tasks(db, service)],
                "emotion": emotion_state.model_dump(),
                "product_scope": product_scope.prompt_payload(),
                "material_context": {
                    "analyses": [item.model_dump() for item in material_analyses],
                    "purchase_proof_refs": purchase_proof_refs,
                    "product_visual_refs": visual_attachment_refs(product_visual_images),
                },
                "pending_product_category": (
                    {
                        "attachment_refs": visual_attachment_refs(product_visual_images),
                        "source_message_id": msg.id,
                    }
                    if product_visual_images and product_scope.status == "needs_category"
                    else None
                ),
                "service_context": {
                    "rules_version": normalized.rules_version,
                    "understanding_source": understanding_source,
                    "routes": [item.model_dump() for item in normalized.route_decisions],
                },
            }
            if parsed.safety or parsed.human_requested:
                request_handoff(
                    db,
                    service,
                    (
                        "请停止使用设备，等待工作人员安全处理"
                        if parsed.safety
                        else "等待工作人员接手；信息和材料已保留"
                    ),
                )
                return {
                    "stop": True,
                    "understanding": parsed.model_dump(),
                    "normalized_request": normalized.model_dump(),
                    "understanding_source": understanding_source,
                }
        # Model-driven minimal clarification (clarify.v1): when understanding
        # identified missing free-text fields and no deterministic guard is
        # waiting, ask for the single most important one before dispatch.
        pending_clarification = None
        if (
            configured
            and parsed.missing_info
            and not awaiting_product_confirmation
            and not (images and product_scope.status == "needs_category")
            and not parsed.safety
            and not parsed.human_requested
            and parsed.dialogue_act not in {"greeting", "thanks", "acknowledgement"}
            and can_ask_clarification(service, parsed.missing_info)
        ):
            try:
                clarification = await structured(
                    ClarificationRequest,
                    CLARIFY_INSTRUCTION,
                    {
                        "message": content[:1200],
                        "missing_info": parsed.missing_info,
                        "confirmed_facts": known,
                        "locale": parsed.locale,
                        "intents": [item.model_dump() for item in parsed.intents[:3]],
                    },
                    runtime,
                )
            except ProviderError:
                clarification = None
            if clarification and clarification.needs_clarification and clarification.field:
                with SessionLocal() as ranking_db:
                    ranking_service = ranking_db.get(Service, service.id)
                    selected, ranking_audit = ranked_question(
                        ranking_db,
                        ranking_service,
                        parsed.model_dump(),
                        question_candidate(
                            clarification.field,
                            "model_gap",
                            task_ids=[
                                item.id for item in active_tasks(ranking_db, ranking_service)
                            ],
                            question=clarification.question,
                            options=[
                                {"value": item.value, "label": item.label}
                                for item in clarification.options
                            ],
                        ),
                        allowed_fields=set(CLARIFIABLE_FIELDS),
                    )
                if selected:
                    pending_clarification = {
                        "field": selected.field,
                        "question": selected.question or "",
                        "options": [item.model_dump() for item in selected.options],
                        "reason": clarification.reason,
                        "question_id": selected.question_id,
                        "ranking_audit": ranking_audit,
                        "source": "understanding",
                    }
        if pending_clarification:
            result = {
                "understanding": parsed.model_dump(),
                "normalized_request": normalized.model_dump(),
                "understanding_source": understanding_source,
                "stop": False,
                "awaiting_product_confirmation": awaiting_product_confirmation,
                "pending_clarification": pending_clarification,
            }
            runtime.complete(
                "understand",
                {
                    "understanding_sha256": sha(parsed.model_dump()),
                    "normalized_request_sha256": sha(normalized.model_dump()),
                    "understanding_source": understanding_source,
                    "stop": False,
                    "awaiting_product_confirmation": awaiting_product_confirmation,
                    "pending_clarification": True,
                },
                recovery={
                    "resume_from": "dispatch",
                    "safe_after": "clarify",
                },
                graph_state={**state, **result},
            )
            return result
        result = {
            "understanding": parsed.model_dump(),
            "normalized_request": normalized.model_dump(),
            "understanding_source": understanding_source,
            "stop": False,
            "awaiting_product_confirmation": awaiting_product_confirmation,
            "product_confirmed_this_turn": product_confirmed_this_turn,
        }
        runtime.complete(
            "understand",
            {
                "understanding_sha256": sha(parsed.model_dump()),
                "normalized_request_sha256": sha(normalized.model_dump()),
                "understanding_source": understanding_source,
                "stop": False,
                "awaiting_product_confirmation": awaiting_product_confirmation,
            },
            recovery={
                "resume_from": ("respond" if awaiting_product_confirmation else "dispatch"),
                "safe_after": "understand",
            },
            graph_state={**state, **result},
        )
        return result

    async def dispatch(state):
        runtime.checkpoint("dispatch", "preparing_next_step", {}, graph_state=state)
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            evidence = facts(db, service)
            pn = value(evidence, "product")
            product_context = service.agent_state.get("product_context") or {}
            product_id = (
                product_context.get("product_id")
                if pn and product_context.get("pn") == pn
                else None
            )
            order_ref = value(evidence, "order_ref")
            grant = grant_for(db, service, order_ref) if order_ref else None
            tasks = active_tasks(db, service)
            inputs = []
            knowledge_task = next((t for t in tasks if t.kind in {"troubleshoot", "usage"}), None)
            order_task = next(
                (t for t in tasks if t.kind in {"logistics", "policy", "after_sales"}),
                None,
            )
            if pn and knowledge_task:
                inputs.append(
                    (
                        knowledge_task,
                        KnowledgeInput(
                            product=pn,
                            product_id=product_id,
                            query=knowledge_task.detail[:2000],
                            locale=state["understanding"].get("locale", "zh-CN"),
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
                "completed_count": sum(not isinstance(item, Exception) for item in completed),
            },
            graph_state={**state, **result},
        )
        return result

    async def reduce(state):
        runtime.checkpoint(
            "reduce",
            "checking_policy",
            {"delegation_refs": state.get("delegation_refs", [])},
            graph_state=state,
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
                    task.state = {
                        **task.state,
                        "knowledge": {"status": "error", "sources": []},
                    }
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
                    previous_hypotheses = {
                        item["hypothesis_id"]: item
                        for item in task.state.get("diagnostic_hypotheses", [])
                    }
                    merged_hypotheses = []
                    for hypothesis in result.result.hypotheses:
                        item = hypothesis.model_dump()
                        previous = previous_hypotheses.get(item["hypothesis_id"])
                        if previous:
                            item["status"] = previous.get("status", item["status"])
                            for field in (
                                "supporting_evidence_refs",
                                "contradicting_evidence_refs",
                                "unverified_conditions",
                            ):
                                item[field] = list(
                                    dict.fromkeys([*item.get(field, []), *previous.get(field, [])])
                                )[-20:]
                            item["next_test_ids"] = previous.get(
                                "next_test_ids", item["next_test_ids"]
                            )
                        merged_hypotheses.append(item)
                    task.state = {
                        **task.state,
                        "knowledge": result.result.model_dump(),
                        "diagnostic_hypotheses": merged_hypotheses,
                    }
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
                (t for t in tasks if t.kind in {"after_sales", "policy", "logistics"}),
                None,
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
                    task.state = {
                        **task.state,
                        "rule_context": {
                            "run_id": state["run_id"],
                            "evidence_version": service.evidence_version,
                            "action": task.state.get("action", "none"),
                        },
                    }
                    task.version += 1
                    refs.append(result.result_id)
        # Model-driven clarification on a retrieval miss (clarify.v1): when the
        # troubleshoot knowledge expert returned no usable answer and the SOP
        # steps are not exhausted, ask for the most important missing free-text
        # field before falling back to staff handoff.
        pending_clarification = None
        if configured:
            with SessionLocal() as db:
                reduce_service = db.get(Service, state["session_id"])
                diagnostic = next(
                    (t for t in active_tasks(db, reduce_service) if t.kind == "troubleshoot"),
                    None,
                )
                knowledge = (diagnostic.state.get("knowledge") or {}) if diagnostic else {}
                no_answer = (
                    bool(knowledge)
                    and knowledge.get("retrieval_status") == "no_answer"
                    and not knowledge.get("sop_id")
                    and not (diagnostic.state.get("sop_exhausted") if diagnostic else False)
                )
                confirmed_facts = {
                    key: item.value.get("value")
                    for key, item in facts(db, reduce_service).items()
                    if item.status == "confirmed"
                }
                understanding = reduce_service.agent_state.get("understanding", {})
            if no_answer and can_ask_clarification(
                reduce_service,
                understanding.get("missing_info", []),
            ):
                try:
                    clarification = await structured(
                        ClarificationRequest,
                        CLARIFY_INSTRUCTION,
                        {
                            "message": (understanding.get("symptom") or "")[:1200],
                            "missing_info": understanding.get("missing_info", []),
                            "confirmed_facts": confirmed_facts,
                            "locale": understanding.get("locale", "zh-CN"),
                            "intents": [],
                        },
                        runtime,
                    )
                except ProviderError:
                    clarification = None
                if clarification and clarification.needs_clarification and clarification.field:
                    with SessionLocal() as ranking_db:
                        ranking_service = ranking_db.get(Service, state["session_id"])
                        selected, ranking_audit = ranked_question(
                            ranking_db,
                            ranking_service,
                            understanding,
                            question_candidate(
                                clarification.field,
                                "model_gap",
                                task_ids=[
                                    item.id
                                    for item in active_tasks(
                                        ranking_db,
                                        ranking_service,
                                    )
                                ],
                                question=clarification.question,
                                options=[
                                    {"value": item.value, "label": item.label}
                                    for item in clarification.options
                                ],
                            ),
                            allowed_fields=set(CLARIFIABLE_FIELDS),
                        )
                    if selected:
                        pending_clarification = {
                            "field": selected.field,
                            "question": selected.question or "",
                            "options": [item.model_dump() for item in selected.options],
                            "reason": clarification.reason,
                            "question_id": selected.question_id,
                            "ranking_audit": ranking_audit,
                            "source": "retrieval",
                        }
        if pending_clarification:
            result = {
                "result_refs": refs,
                "go_clarify": True,
                "pending_clarification": pending_clarification,
            }
            runtime.complete(
                "reduce",
                {"result_refs": refs, "go_clarify": True},
                recovery={
                    "resume_from": "dispatch",
                    "safe_after": "clarify",
                },
                graph_state={**state, **result},
            )
            return result
        result = {"result_refs": refs}
        runtime.complete("reduce", result, graph_state={**state, **result})
        return result

    async def respond(state):
        runtime.checkpoint(
            "respond",
            "preparing_next_step",
            {"result_refs": state.get("result_refs", [])},
            graph_state=state,
        )
        # 模型裁决放在事务外：避免持锁等待模型返回。
        qa_acceptance = await evaluate_qa_acceptance(runtime, state["session_id"])
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                raise StaleRun()
            response, card, citations = decide_response(
                db,
                service,
                state["understanding"],
                run_id=state["run_id"],
                qa_acceptance=qa_acceptance,
                product_confirmed_this_turn=state.get("product_confirmed_this_turn", False),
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

    async def clarify(state):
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

    graph = StateGraph(GraphState)
    graph.add_node("understand", understand)
    graph.add_node("dispatch", dispatch)
    graph.add_node("reduce", reduce)
    graph.add_node("respond", respond)
    graph.add_node("clarify", clarify)
    graph.add_conditional_edges(
        START,
        lambda state: state.get("resume_from", "understand"),
        {"understand": "understand", "dispatch": "dispatch", "respond": "respond"},
    )
    graph.add_conditional_edges(
        "understand",
        lambda state: (
            END
            if state.get("stop")
            else "clarify"
            if state.get("pending_clarification")
            else "respond"
            if (
                state.get("awaiting_product_confirmation")
                or (
                    state["understanding"].get("dialogue_act")
                    in {"greeting", "thanks", "acknowledgement"}
                    # 「确认型号 T2280」常被归为 acknowledgement，但该轮刚把
                    # 产品从无到有确认，排障/咨询任务首次具备检索条件，
                    # 必须进 dispatch 检索官方资料，不能按应答语短路。
                    and not state.get("product_confirmed_this_turn")
                )
            )
            else "dispatch"
        ),
    )
    graph.add_edge("dispatch", "reduce")
    graph.add_conditional_edges(
        "reduce",
        lambda state: "clarify" if state.get("go_clarify") else "respond",
        {"clarify": "clarify", "respond": "respond"},
    )
    graph.add_edge("respond", END)
    graph.add_edge("clarify", END)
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
        if configured and role != "rule":
            # 工具选择是轻量分类任务：用 classify 角色（可配快速非思考模型），
            # 避免思考模型长推理拖慢专家链路（曾出现 45s+）。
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
                role="classify",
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
        knowledge_task_kind = ""
        if role == "knowledge":
            with SessionLocal() as db:
                projection = active_projection(db)
                sops = find_sops(
                    db,
                    binding.task_input.product,
                    binding.task_input.query,
                    db.get(Service, binding.session_id),
                )
                sops = [sop for sop in sops if projection.allows("sop", sop.id, sop_hash(sop))]
                task = db.get(Task, binding.service_task_id)
                knowledge_task_kind = task.kind if task else ""
        if (
            role == "knowledge"
            and configured
            and output.retrieval_status == "answerable"
            and output.sources
        ):
            try:
                selection = await structured(
                    KnowledgeSelection,
                    "Select only sources which support this symptom; empty selection "
                    "means no answer. "
                    "Choose a SOP only from provided published SOP IDs, never invent a step.",
                    {
                        "query": binding.task_input.query,
                        "product": binding.task_input.product,
                        "sources": output.sources,
                        "published_sop_ids": [s.id for s in sops],
                    },
                    runtime,
                    role="classify",
                )
            except ProviderError:
                selection = None
            if selection is not None:
                if any(s not in output.source_ids for s in selection.source_ids):
                    raise ProviderError("UNSUPPORTED_CITATION")
                if selection.sop_id and selection.sop_id not in {s.id for s in sops}:
                    raise ProviderError("UNPUBLISHED_SOP")
                output.sources = [s for s in output.sources if s["id"] in selection.source_ids]
                output.source_ids = selection.source_ids
                output.sop_id = selection.sop_id
                output.status = "supported" if output.sources or output.sop_id else "no_answer"
                # found must stay in sync with the final status: a selection that
                # discards every retrieved source is a no_answer outcome, not a
                # found one, otherwise the KnowledgeResult validator rejects it.
                output.found = bool(output.sources or output.sop_id)
                output.retrieval_status = "answerable" if output.found else "no_answer"
        if role == "knowledge":
            selected_sops = [sop for sop in sops if not output.sop_id or sop.id == output.sop_id]
            output.hypotheses = (
                build_diagnostic_hypotheses(
                    binding.task_input.product,
                    binding.task_input.query,
                    output.sources,
                    selected_sops,
                )
                if knowledge_task_kind == "troubleshoot"
                else []
            )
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
    for name, node in (
        ("load", load),
        ("plan", plan),
        ("tool", tool),
        ("verify", verify),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "load")
    graph.add_edge("load", "plan")
    graph.add_edge("plan", "tool")
    graph.add_edge("tool", "verify")
    graph.add_edge("verify", END)
    return graph.compile()


def decide_response(
    db,
    service,
    understanding,
    *,
    run_id=None,
    qa_acceptance=None,
    product_confirmed_this_turn=False,
):
    evidence = facts(db, service)
    pn = value(evidence, "product")
    tasks = active_tasks(db, service)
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
