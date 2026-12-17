"""Normalize purchase documents and visual evidence."""

import re
from datetime import datetime

from app.agent.domain import sha
from app.agent.schemas import MaterialIntake, Understanding, VisualEvidence
from app.agent.understanding import analyze_text
from app.product_scope import catalog_categories, category_options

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
    structured,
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
        str(item.get("material_type") or "") for item in understanding.get("material_analyses", [])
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
