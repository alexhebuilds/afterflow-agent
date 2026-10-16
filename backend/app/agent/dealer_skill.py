"""Deterministic dealer-intake skill used by the coordinator.

The Codex skill documents the policy; this module is the runtime projection of the
same contract. It only prepares a buyer-visible card. It never decides dealer
authorization, warranty, or action eligibility.
"""

from typing import Literal

from sqlalchemy.orm import Session

from app.agent.domain import value
from app.db import User

DEALER_INTAKE_FIELDS = (
    "product",
    "order_ref",
    "country",
    "seller",
    "purchase_date",
    "purchase_proof",
)
DEALER_REQUIRED_FIELDS = ("country", "seller", "purchase_date", "purchase_proof")


def _candidate(evidence: dict, field: str) -> tuple[str | None, str]:
    item = evidence.get(field)
    if not item or item.status not in {"confirmed", "inferred"}:
        return None, "missing"
    candidate = item.value.get("value")
    if candidate is None or candidate == "":
        return None, "missing"
    return str(candidate), "confirmed" if item.status == "confirmed" else "suggested"


def _preference_candidate(service, field: str) -> str | None:
    preferences = (service.agent_state.get("care_card") or {}).get("preferences") or {}
    if field == "country":
        region = (preferences.get("region") or {}).get("country")
        return str(region).upper() if region else None
    if field == "product":
        recent = preferences.get("recent_product") or {}
        product = recent.get("product_number") or recent.get("product") or recent.get("pn")
        return str(product).upper() if product else None
    return None


def _field(
    name: str,
    label: str,
    input_type: Literal["readonly", "country", "text", "date", "attachment"],
    value_: str | None,
    status: Literal["confirmed", "suggested", "missing"],
    source: Literal["current_service", "extracted", "saved_preference", "missing"],
    *,
    required: bool,
) -> dict:
    return {
        "name": name,
        "label": label,
        "input_type": input_type,
        "value": value_,
        "status": status,
        "source": source,
        "required": required,
        "editable": input_type != "readonly",
    }


def build_dealer_intake_card(db: Session, service, evidence: dict, *, card_id: str) -> dict:
    """Build one progressive dealer card from service facts and consented preferences."""

    labels = {
        "product": ("产品型号", "readonly"),
        "order_ref": ("订单编号", "readonly"),
        "country": ("购买国家或地区", "country"),
        "seller": ("购买商家", "text"),
        "purchase_date": ("购买日期", "date"),
        "purchase_proof": ("购买凭证", "attachment"),
    }
    fields = []
    for name in DEALER_INTAKE_FIELDS:
        candidate, status = _candidate(evidence, name)
        source = (
            "current_service"
            if status == "confirmed"
            else "extracted"
            if status == "suggested"
            else "missing"
        )
        if not candidate:
            candidate = _preference_candidate(service, name)
            if candidate:
                status = "suggested"
                source = "saved_preference"
        label, input_type = labels[name]
        fields.append(
            _field(
                name,
                label,
                input_type,
                candidate,
                status,
                source,
                required=name in DEALER_REQUIRED_FIELDS,
            )
        )
    missing = [
        item["name"]
        for item in fields
        if item["required"] and item["status"] == "missing"
    ]
    owner = db.get(User, service.owner)
    return {
        "id": card_id,
        "kind": "dealer",
        "title": "核对购买渠道信息",
        "summary": (
            "官方订单暂未找到。请核对已预填信息并补充缺失内容，"
            "之后再分别核验经销商授权和质保。"
        ),
        "fields": fields,
        "missing_fields": missing,
        "can_remember": bool(owner and owner.role == "buyer"),
        "memory_notice": (
            "商家、订单号、购买日期、凭证、SN 与地址引用会保存在本服务内供后续核验，"
            "但不会带入其他服务；只有购买地区和最近产品可在你勾选后写入长期偏好。"
        ),
    }


def dealer_card_value(card: dict, field: str) -> str | None:
    """Return a prefilled card value without treating it as confirmed evidence."""

    item = next((item for item in card.get("fields", []) if item.get("name") == field), None)
    return str(item["value"]) if item and item.get("value") else None


def current_product(evidence: dict) -> str | None:
    """Return only a confirmed product for optional preference persistence."""

    product = value(evidence, "product")
    return str(product) if product else None
