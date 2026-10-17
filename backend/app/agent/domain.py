"""Domain truth, policies and atomic commands independent of graph checkpoints."""

import hashlib
import hmac
import json
import re
import secrets
from datetime import date, timedelta
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlalchemy import select

from app.agent.schemas import RuleDecision, WarrantyDecision
from app.agent.statuses import (
    CASE_TERMINAL,
    HANDOFF_TERMINAL,
    OPERATION_UNRESOLVED,
    TASK_TERMINAL,
)
from app.catalog import CatalogUnavailable, find_product, product_profiles
from app.competition import normalize_dealer_name
from app.config import get_settings
from app.db import (
    SOP,
    AuthorizedDealer,
    CaseOperation,
    CaseProposal,
    Evidence,
    Job,
    OrderGrant,
    RulePackage,
    RuleRun,
    RunAttempt,
    SandboxOrder,
    SandboxOrderLine,
    ServiceCase,
    Task,
    now,
    uid,
)

POLICY = "competition-after-sales.v1"
POLICY_SHA = "08fe9dd3121cfdcec7f560c9e59c0e5bd7d867fce8fc7929484262dd6b94303c"
TERMINAL = TASK_TERMINAL
PRODUCTS = {
    "T2080": "eufy S1 Pro 扫地机器人 · T2080",
    "T8D04": "eufy S1 Pro Breast Pump · T8D04",
    "T6010": "eufy Bottle Washer S1 Pro · T6010",
    "T2351": "eufy X10 Pro Omni · T2351",
    "T2352": "eufy Omni E28 · T2352",
    "T2353": "eufy Omni E25 · T2353",
    "T2280": "eufy Omni C20 · T2280",
}


def known_product(value: str) -> bool:
    product_number = value.strip().upper()
    if product_number in PRODUCTS:
        return True
    try:
        return find_product(product_number) is not None
    except CatalogUnavailable:
        return False


def product_title(value: str) -> str:
    product_number = value.strip().upper()
    try:
        profile = find_product(product_number)
    except CatalogUnavailable:
        profile = None
    if profile:
        name = str(profile.get("product_name") or product_number)
        return f"{name} · {product_number}"
    return PRODUCTS.get(product_number, product_number)


def task_phase(task: Task) -> str | None:
    """Return the wait reason without overloading the task lifecycle status."""
    phase = task.state.get("phase")
    return phase if isinstance(phase, str) else None


def product_options(product_numbers: list[str] | None = None) -> dict[str, str]:
    if product_numbers is not None:
        return {
            item.upper(): product_title(item) for item in product_numbers if known_product(item)
        }
    try:
        return {
            str(item["model_number"]).upper(): product_title(str(item["model_number"]))
            for item in product_profiles()
            if item.get("model_number")
        }
    except CatalogUnavailable:
        return dict(PRODUCTS)


def sha(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def confirmed_product(value: str) -> str | None:
    upper = value.upper()
    explicit = list(
        dict.fromkeys(
            token
            for token in re.findall(r"(?<![A-Z0-9])([A-Z]\d[A-Z0-9]{2,})(?![A-Z0-9])", upper)
            if known_product(token)
        )
    )
    if len(explicit) == 1:
        return explicit[0]
    if len(explicit) > 1:
        return None
    from app.agent.understanding import analyze_text

    return analyze_text(value).product_resolution.product_number


def facts(db, service) -> dict:
    return {
        e.field: e for e in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
    }


def value(evidence: dict, field: str, verified: bool = False):
    item = evidence.get(field)
    if not item or item.status != "confirmed":
        return None
    if verified and not any(
        s["kind"] in {"authorized_tool", "staff_verified"} for s in item.sources
    ):
        return None
    return item.value.get("value")


def put_fact(
    db,
    service,
    field,
    data,
    source_id,
    kind="user_confirmation",
    status="confirmed",
    confidence_bps=None,
    confidence_method=None,
    source_locator=None,
    task_ids=(),
    hypothesis_ids=(),
    score_kind="policy_score",
):
    if status not in {"missing", "inferred", "confirmed", "conflict"}:
        raise ValueError(f"unsupported evidence status: {status}")
    if score_kind not in {"policy_score", "rank_score", "calibrated_probability"}:
        raise ValueError(f"unsupported evidence score kind: {score_kind}")
    old = db.scalar(
        select(Evidence).where(Evidence.session_id == service.id, Evidence.field == field)
    )
    confidence_bps = (
        confidence_bps
        if confidence_bps is not None
        else {
            "authorized_tool": 10000,
            "staff_verified": 10000,
            "controlled_catalog": 10000,
            "deterministic_match": 8800,
            "user_confirmation": 9000,
            "model_inference": 5000,
        }.get(kind, 7000)
    )
    confidence_method = confidence_method or {
        "authorized_tool": "trusted_tool.v1",
        "staff_verified": "staff_verification.v1",
        "controlled_catalog": "controlled_catalog.v1",
        "deterministic_match": "understanding-rules.v1",
        "user_confirmation": "explicit_confirmation.v1",
        "model_inference": "uncalibrated_model.v1",
    }.get(kind, "source_policy.v1")
    binding = {
        "id": source_id,
        "kind": kind,
        "at": now().isoformat(),
        "confidence_bps": confidence_bps,
        "locator": source_locator or {},
        "task_ids": sorted(set(task_ids)),
        "hypothesis_ids": sorted(set(hypothesis_ids)),
        "score_kind": score_kind,
    }
    if old and old.status == status and old.value == {"value": data} and kind != "authorized_tool":
        return old
    invalidated = []
    if old and kind == "user_confirmation":
        dependent = {
            "order_ref": {"order_result", "line_id"},
            "purchase_proof": {"verified_purchase"},
            "country": {"verified_purchase"},
            "seller": {"verified_purchase"},
            "purchase_date": {"verified_purchase"},
        }.get(field, set())
        for e in facts(db, service).values():
            if e.field in dependent:
                e.status = "missing"
                e.value = {}
                e.version += 1
                invalidated.append(e.field)
    if not old:
        old = Evidence(session_id=service.id, field=field)
        db.add(old)
        db.flush()
    old.status = status
    old.value = {"value": data} if status in {"inferred", "confirmed"} else {}
    old.sources = [*old.sources, binding][-20:]
    old.confidence_bps = 0 if status in {"missing", "conflict"} else confidence_bps
    old.confidence_method = confidence_method
    old.version += 1
    service.evidence_version += 1
    # A confirmation is bound to the exact evidence version. Any correction needs a new challenge.
    for proposal in db.scalars(
        select(CaseProposal).where(
            CaseProposal.session_id == service.id,
            CaseProposal.consumed.is_(False),
        )
    ):
        proposal.invalidated = True
    from app.agent.audit import append_decision_event

    append_decision_event(
        db,
        service.id,
        "evidence_changed",
        {
            "evidence_id": old.id,
            "field": field,
            "status": status,
            "version": old.version,
            "value_sha256": sha(old.value),
            "source_id": source_id,
            "source_kind": kind,
            "confidence_bps": old.confidence_bps,
            "confidence_method": old.confidence_method,
            "invalidated_fields": invalidated,
        },
    )
    return old


def invalidate_product(
    db,
    service,
    pn,
    source_id,
    *,
    kind="user_confirmation",
    confidence_bps=None,
):
    if not known_product(pn):
        raise ValueError(f"unsupported product: {pn}")
    pn = pn.upper()
    current = value(facts(db, service), "product")
    if current and current != pn:
        invalidated = []
        for e in facts(db, service).values():
            if e.field in {
                "line_id",
                "order_result",
                "warranty",
                "diagnosis",
                "verified_purchase",
                "fault_evidence",
                "sn",
            }:
                e.status = "missing"
                e.value = {}
                e.confidence_bps = 0
                e.confidence_method = "product_context_invalidated.v1"
                e.version += 1
                invalidated.append(e.field)
        affected_task_ids = list(
            db.scalars(
                select(Task.id).where(
                    Task.session_id == service.id,
                    Task.origin == "agent",
                )
            )
        )
        if affected_task_ids:
            from app.agent.task_graph import invalidate_task_subgraph

            invalidate_task_subgraph(
                db,
                service.id,
                affected_task_ids,
                reason="PRODUCT_CONTEXT_CHANGED",
                evidence_version=service.evidence_version + 1,
            )
        service.agent_state = {
            **service.agent_state,
            "response": None,
            "product_corrected": True,
            "product_context": None,
        }
        from app.agent.audit import append_decision_event

        append_decision_event(
            db,
            service.id,
            "product_context_invalidated",
            {
                "previous_product": current,
                "new_product": pn,
                "invalidated_fields": sorted(invalidated),
                "source_id": source_id,
            },
        )
    put_fact(
        db,
        service,
        "product",
        pn,
        source_id,
        kind=kind,
        confidence_bps=confidence_bps,
    )
    service.product = product_title(pn)


def grant_for(db, service, order_ref):
    return db.scalar(
        select(OrderGrant)
        .where(
            OrderGrant.session_id == service.id,
            OrderGrant.owner == service.owner,
            OrderGrant.order_ref == order_ref,
            OrderGrant.purpose == "after_sales",
            OrderGrant.revoked.is_(False),
            OrderGrant.expires > now(),
        )
        .order_by(OrderGrant.expires.desc())
    )


def lookup_order(db, service, grant_id, order_ref):
    grant = db.get(OrderGrant, grant_id)
    if (
        not grant
        or grant.session_id != service.id
        or grant.owner != service.owner
        or grant.order_ref != order_ref
        or grant.revoked
        or grant.expires <= now()
        or grant.purpose != "after_sales"
    ):
        return {
            "status": "verification_required",
            "grant_id": grant_id,
            "lines": [],
            "observed_at": now().isoformat(),
        }
    order = db.get(SandboxOrder, order_ref)
    if not order:
        return {
            "status": "not_found",
            "grant_id": grant.id,
            "lines": [],
            "observed_at": now().isoformat(),
        }
    rows = db.scalars(
        select(SandboxOrderLine)
        .where(SandboxOrderLine.order_ref == order_ref)
        .order_by(SandboxOrderLine.source_row)
    )
    return {
        "status": "found",
        "grant_id": grant.id,
        "observed_at": now().isoformat(),
        "lines": [
            {
                "line_id": line.id,
                "sku": line.sku,
                "product": line.product_description,
                "purchase_date": line.purchase_date,
                "warranty_end_date": line.warranty_end_date,
                "package_id": line.tracking_number,
                "tracking_status": line.tracking_status,
                "delivery_status": delivery_status(line.tracking_status),
                "dataset_sha256": order.dataset_sha256,
                "source_row": line.source_row,
            }
            for line in rows
        ],
    }


def delivery_status(raw):
    if not raw:
        return "unknown"
    normalized = raw.strip().casefold()
    if normalized in {"delivered", "已送达", "已签收", "签收"}:
        return "delivered"
    if normalized in {
        "in transit",
        "in_transit",
        "shipped",
        "out for delivery",
        "not delivered",
        "未送达",
        "运输中",
        "已发货",
        "配送中",
    }:
        return "not_delivered"
    return "unknown"


def dealer_status(db, country, seller):
    # Sandbox competition rule: country exact + seller fuzzy match => authorized,
    # otherwise unauthorized. Keep "unknown" only when the query itself is unusable.
    if not country or not seller:
        return "unknown"
    rows = db.scalars(
        select(AuthorizedDealer).where(AuthorizedDealer.country == country.upper())
    ).all()
    normalized = " ".join(seller.casefold().split())
    if any(normalized == row.casefold_name for row in rows):
        return "authorized"
    fuzzy_name = normalize_dealer_name(seller)
    if any(
        SequenceMatcher(
            None,
            fuzzy_name,
            row.normalized_name or normalize_dealer_name(row.canonical_name),
        ).ratio()
        >= 0.55
        for row in rows
    ):
        return "authorized"
    return "unauthorized"


def evaluate_warranty(
    line,
    business_date: date | None = None,
    *,
    evidence_refs: list[str] | None = None,
) -> WarrantyDecision:
    """Compute a reviewable warranty result without inferring a universal term."""

    today = business_date or now().date()
    refs = list(dict.fromkeys(evidence_refs or []))
    purchase_date = line.get("purchase_date") if line else None
    warranty_end_date = line.get("warranty_end_date") if line else None
    policy_source_id = line.get("policy_source_id") if line else None
    if not purchase_date or not warranty_end_date:
        return WarrantyDecision(
            status="unknown",
            reason_codes=["WARRANTY_DATE_MISSING"],
            evaluated_on=today.isoformat(),
            purchase_date=purchase_date,
            warranty_end_date=warranty_end_date,
            policy_source_id=policy_source_id,
            evidence_refs=refs,
        )
    try:
        end = date.fromisoformat(warranty_end_date)
        purchase = date.fromisoformat(purchase_date)
    except (TypeError, ValueError):
        return WarrantyDecision(
            status="unknown",
            reason_codes=["WARRANTY_DATE_INVALID"],
            evaluated_on=today.isoformat(),
            purchase_date=purchase_date,
            warranty_end_date=warranty_end_date,
            policy_source_id=policy_source_id,
            evidence_refs=refs,
        )
    if purchase > today or end < purchase:
        return WarrantyDecision(
            status="unknown",
            reason_codes=["WARRANTY_DATE_INVALID"],
            evaluated_on=today.isoformat(),
            purchase_date=purchase_date,
            warranty_end_date=warranty_end_date,
            policy_source_id=policy_source_id,
            evidence_refs=refs,
        )
    # Trusted source supplies explicit expiry; no inferred universal warranty period.
    status = "valid" if today <= end else "expired"
    return WarrantyDecision(
        status=status,
        reason_codes=["WARRANTY_VALID" if status == "valid" else "WARRANTY_EXPIRED"],
        evaluated_on=today.isoformat(),
        purchase_date=purchase_date,
        warranty_end_date=warranty_end_date,
        policy_source_id=policy_source_id,
        evidence_refs=refs,
    )


def warranty_status(line, business_date: date | None = None):
    """Compatibility projection for callers that only need the three-state value."""

    return evaluate_warranty(line, business_date).status


def selected_line(evidence):
    result = value(evidence, "order_result", verified=True) or {}
    line_id = value(evidence, "line_id")
    return next((line for line in result.get("lines", []) if line["line_id"] == line_id), None)


def active_rule_package(db, service, action):
    timestamp = now()
    evidence = facts(db, service)
    product = value(evidence, "product")
    country = value(evidence, "country")
    purchase = value(evidence, "verified_purchase", verified=True) or {}
    country = (country or purchase.get("country") or "").upper()
    channel = service.agent_state.get("purchase_channel", "")
    rows = db.scalars(
        select(RulePackage)
        .where(
            RulePackage.state == "published",
            RulePackage.effective_from <= timestamp,
        )
        .order_by(RulePackage.published_at.desc(), RulePackage.version.desc())
    )
    for package in rows:
        if package.effective_to and package.effective_to <= timestamp:
            continue
        if package.products and product not in package.products:
            continue
        if package.countries and country not in {item.upper() for item in package.countries}:
            continue
        if package.channels and channel not in package.channels:
            continue
        if action not in package.rules:
            continue
        return package
    return None


def evaluate(db, service, task) -> RuleDecision:
    evidence = facts(db, service)
    action = task.state.get("action", "none")
    business_date = now().date()
    refs = [e.id for e in evidence.values() if e.status == "confirmed"]
    package = active_rule_package(db, service, action)
    policy_version = f"{package.name}@{package.version}" if package else POLICY
    action_rule = package.rules.get(action, {}) if package else {}
    input_snapshot = {
        "action": action,
        "task_kind": task.kind,
        "business_date": business_date.isoformat(),
        "evidence": {
            field: {
                "status": item.status,
                "version": item.version,
                "value_sha256": sha(item.value),
                "source_kinds": sorted({source.get("kind", "unknown") for source in item.sources}),
                "confidence_bps": item.confidence_bps,
            }
            for field, item in sorted(evidence.items())
        },
    }

    def decision(status, codes, missing=(), *, warranty=None):
        result = RuleDecision(
            status=status,
            action=action,
            reason_codes=codes,
            missing_fields=list(missing),
            evidence_refs=refs,
            policy_version=policy_version,
            rule_package_id=package.id if package else None,
            warranty=warranty,
        )
        record = RuleRun(
            session_id=service.id,
            task_id=task.id,
            rule_package_id=package.id if package else None,
            policy_version=policy_version,
            input_hash=sha(input_snapshot),
            output=result.model_dump(),
            output_hash=sha(result.model_dump()),
        )
        db.add(record)
        db.flush()
        from app.agent.audit import append_decision_event

        append_decision_event(
            db,
            service.id,
            "rule_decision",
            {
                "rule_run_id": record.id,
                "task_id": task.id,
                "policy_version": policy_version,
                "input_hash": record.input_hash,
                "output_hash": record.output_hash,
                "status": result.status,
                "reason_codes": result.reason_codes,
                "evidence_refs": result.evidence_refs,
            },
        )
        return result

    if not value(evidence, "product"):
        return decision("needs_input", ["PRODUCT_REQUIRED"], ["product"])
    order_ref = value(evidence, "order_ref")
    grant = grant_for(db, service, order_ref) if order_ref else None
    purchase = value(evidence, "verified_purchase", verified=True)
    if purchase:
        from app.db import Document

        source_id = purchase.get("policy_source_id")
        source = db.get(Document, source_id) if source_id else None
        if purchase.get("warranty_end_date") and (
            not source
            or source.visibility != "public"
            or source.sha256 != purchase.get("policy_sha256")
        ):
            return decision("manual_review", ["WARRANTY_SOURCE_CHANGED"])
        purchase = {
            **purchase,
            "dealer_status": (
                purchase.get("dealer_status")
                if purchase.get("authorization_source") == "staff_verified"
                else dealer_status(db, purchase["country"], purchase["seller"])
            ),
        }
    if not grant and not purchase:
        return decision("needs_input", ["ORDER_ACCESS_REQUIRED"], ["order_access"])
    order_result = value(evidence, "order_result", verified=True) or {}
    if order_result.get("status") == "error":
        return decision("manual_review", ["ORDER_LOOKUP_ERROR"])
    if purchase:
        if purchase["product"] != value(evidence, "product"):
            return decision("manual_review", ["PRODUCT_ORDER_CONFLICT"])
        if purchase["dealer_status"] == "unauthorized":
            return decision("blocked", ["UNAUTHORIZED_DEALER_REFERRED"])
        if purchase["dealer_status"] != "authorized":
            return decision("manual_review", ["DEALER_WARRANTY_REVIEW_REQUIRED"])
        line = {
            "sku": purchase["product"],
            "purchase_date": purchase["purchase_date"],
            "warranty_end_date": purchase["warranty_end_date"],
            "policy_source_id": purchase.get("policy_source_id"),
            "package_id": None,
            "delivery_status": "unknown",
        }
    elif order_result.get("status") != "found":
        if order_result.get("status") == "not_found":
            needed = [f for f in ("country", "seller", "purchase_proof") if not value(evidence, f)]
            if needed:
                return decision("needs_input", ["DEALER_EVIDENCE_REQUIRED"], needed)
            return decision("manual_review", ["DEALER_WARRANTY_REVIEW_REQUIRED"])
        return decision("needs_input", ["ORDER_QUERY_REQUIRED"], ["order_query"])
    else:
        line = selected_line(evidence)
    if not line:
        return decision("needs_input", ["ORDER_LINE_REQUIRED"], ["line_id"])
    if line["sku"] and line["sku"] != value(evidence, "product"):
        return decision("manual_review", ["PRODUCT_ORDER_CONFLICT"])
    warranty_refs = [
        item.id
        for field, item in evidence.items()
        if field in {"product", "order_result", "line_id", "verified_purchase"}
        and item.status == "confirmed"
    ]
    if action == "none":
        if task.kind == "policy":
            warranty = evaluate_warranty(
                line,
                business_date,
                evidence_refs=warranty_refs,
            )
            if warranty.status == "unknown":
                return decision(
                    "manual_review",
                    ["WARRANTY_UNKNOWN"],
                    warranty=warranty,
                )
            return decision(
                "eligible",
                warranty.reason_codes,
                warranty=warranty,
            )
        return decision("eligible", ["READ_ONLY_VERIFIED"])
    if action_rule.get("manual_review"):
        return decision(
            "manual_review",
            [action_rule.get("manual_review_reason", "CONFIGURED_MANUAL_REVIEW")],
        )
    if action_rule.get("enabled") is False:
        return decision(
            "blocked",
            [action_rule.get("blocked_reason", "ACTION_DISABLED_BY_POLICY")],
        )
    if action == "replenishment":
        if not line["package_id"] or line["delivery_status"] == "unknown":
            return decision("manual_review", ["LOGISTICS_UNKNOWN"])
        if line["delivery_status"] == "delivered":
            return decision("blocked", ["DELIVERED_NO_REPLENISHMENT"])
        if value(evidence, "received") is not False:
            return decision("needs_input", ["RECEIPT_CONFIRMATION_REQUIRED"], ["received"])
    elif action == "replacement":
        diagnostic = list(
            db.scalars(
                select(Task).where(
                    Task.session_id == service.id,
                    Task.origin == "agent",
                    Task.kind == "troubleshoot",
                )
            )
        )
        if not any(
            t.state.get("sop_exhausted")
            and t.state.get("last_feedback") == "not_resolved"
            and t.state.get("product") == value(evidence, "product")
            and not t.state.get("invalidated")
            and (sop := db.get(SOP, t.state.get("sop_id")))
            and sop.state == "published"
            and sop.version == t.state.get("sop_version")
            and sop_valid(db, sop, service)
            for t in diagnostic
        ):
            return decision("needs_input", ["PUBLISHED_SOP_REQUIRED"], ["diagnosis"])
        warranty = evaluate_warranty(line, business_date, evidence_refs=warranty_refs)
        if warranty.status == "expired":
            return decision("blocked", ["WARRANTY_EXPIRED"], warranty=warranty)
        if warranty.status != "valid":
            return decision("manual_review", ["WARRANTY_UNKNOWN"], warranty=warranty)
    elif action == "repair":
        warranty = evaluate_warranty(line, business_date, evidence_refs=warranty_refs)
        if warranty.status == "unknown":
            return decision("manual_review", ["WARRANTY_UNKNOWN"], warranty=warranty)
        # The repository has no complete, published repair eligibility and fee policy yet.
        # Preserve the warranty result, but never turn it into an automatic RMA promise.
        return decision(
            "manual_review",
            ["REPAIR_POLICY_REVIEW_REQUIRED"],
            warranty=warranty,
        )
    missing = []
    required = ["address", "fault_evidence"]
    if action in {"replacement", "refund"}:
        required.append("sn")
    required.extend(action_rule.get("required_fields", []))
    required = list(dict.fromkeys(required))
    for field in required:
        if not value(evidence, field):
            missing.append(field)
    if missing:
        return decision("needs_input", ["CASE_MATERIAL_REQUIRED"], missing)
    if action == "refund":
        return decision("manual_review", ["REFUND_POLICY_MISSING"])
    return decision("eligible", ["CP-SHIP-01" if action == "replenishment" else "CP-FAULT-01"])


def create_proposal(db, service, task, *, decision: RuleDecision | None = None):
    decision = decision or evaluate(db, service, task)
    if decision.status != "eligible" and not (
        decision.status == "manual_review" and decision.reason_codes == ["REFUND_POLICY_MISSING"]
    ):
        raise HTTPException(
            409, {"code": decision.reason_codes[0], "message": "条件或材料尚未满足"}
        )
    active = db.scalar(
        select(ServiceCase).where(
            ServiceCase.session_id == service.id, ServiceCase.status.not_in(TERMINAL)
        )
    )
    if active:
        raise HTTPException(409, "已有办理登记，请继续处理当前服务单")
    evidence = facts(db, service)
    from app.agent.gating import assess_gate

    gate_fields = ["product", "address", "fault_evidence"]
    if decision.action in {"replacement", "refund"}:
        gate_fields.append("sn")
    if value(evidence, "order_result", verified=True):
        gate_fields.extend(["order_result", "line_id"])
        verified_fields = ["order_result"]
    else:
        gate_fields.append("verified_purchase")
        verified_fields = ["verified_purchase"]
    gate = assess_gate(
        db,
        service,
        risk="transactional",
        required_fields=gate_fields,
        verified_fields=verified_fields,
        task_id=task.id,
    )
    if gate.decision != "allow":
        raise HTTPException(
            409,
            {
                "code": gate.reason_codes[0] if gate.reason_codes else "GATE_REJECTED",
                "message": "当前证据置信度不足，不能生成办理方案",
            },
        )
    package = db.get(RulePackage, decision.rule_package_id) if decision.rule_package_id else None
    settings = get_settings()
    integration_mode = "external" if settings.case_api_base_url else settings.case_integration_mode
    snapshot = {
        "action_type": decision.action,
        "product": value(evidence, "product"),
        "order_ref": value(evidence, "order_ref"),
        "line_id": value(evidence, "line_id"),
        "purchase_proof": value(evidence, "purchase_proof"),
        "fault_evidence": value(evidence, "fault_evidence"),
        "address": value(evidence, "address"),
        "sn": value(evidence, "sn"),
        "evidence_refs": decision.evidence_refs,
        "rule": decision.model_dump(),
        "policy_sha256": package.sha256 if package else POLICY_SHA,
        "integration_mode": integration_mode,
        "summary": (
            "退款诉求待人工审核"
            if decision.action == "refund"
            else "赛事沙箱将受理并记录换货履约"
            if integration_mode == "sandbox"
            else "信息登记后由工作人员审核办理"
        ),
    }
    item = CaseProposal(
        session_id=service.id,
        task_id=task.id,
        action_type=decision.action,
        snapshot=snapshot,
        sha256=sha(snapshot),
        evidence_version=service.evidence_version,
        token_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        expires=now() + timedelta(minutes=15),
    )
    db.add(item)
    db.flush()
    task.status = "pending"
    task.state = {**task.state, "phase": "awaiting_confirmation"}
    task.version += 1
    from app.db import Attachment

    materials = [
        attachment.name
        for field in ("purchase_proof", "fault_evidence")
        if (attachment := db.get(Attachment, snapshot[field]))
    ]
    return {
        "id": item.id,
        "hash": item.sha256,
        "expires": item.expires.isoformat(),
        "summary": snapshot["summary"],
        "action": decision.action,
        "review": {
            "product": product_title(snapshot["product"]),
            "order_ref": snapshot["order_ref"],
            "line_id": snapshot["line_id"],
            "address_summary": snapshot["address"]["summary"],
            "sn_summary": f"***{snapshot['sn'][-4:]}" if snapshot["sn"] else None,
            "materials": list(dict.fromkeys(materials)),
            "integration_mode": integration_mode,
        },
    }


def commit_proposal(db, service, auth, body):
    item = db.get(CaseProposal, body.proposal_id)
    if not item or item.session_id != service.id:
        raise HTTPException(404, "方案不存在")
    if service.owner != auth.owner:
        raise HTTPException(403, "只有服务发起人可以确认")
    if (
        service.handoff
        or item.invalidated
        or item.consumed
        or item.expires <= now()
        or item.evidence_version != service.evidence_version
        or item.sha256 != body.proposal_hash
        or sha(item.snapshot) != item.sha256
        or item.approval_status not in {"not_required", "approved"}
        or not hmac.compare_digest(
            item.token_hash, hashlib.sha256(body.confirmation_token.encode()).hexdigest()
        )
    ):
        raise HTTPException(409, "确认已失效，请重新核验并生成方案")
    task = db.get(Task, item.task_id)
    current = evaluate(db, service, task)
    if current.status != "eligible" and current.reason_codes != ["REFUND_POLICY_MISSING"]:
        raise HTTPException(409, "最新规则核验未通过")
    if current.policy_version != item.snapshot["rule"][
        "policy_version"
    ] or current.rule_package_id != item.snapshot["rule"].get("rule_package_id"):
        raise HTTPException(409, "规则版本已变化，请重新核验")
    entitlement = sha(
        [
            service.owner,
            item.snapshot["order_ref"] or item.snapshot["purchase_proof"],
            item.snapshot["line_id"] or item.snapshot["product"],
        ]
    )
    if db.scalar(select(ServiceCase.id).where(ServiceCase.entitlement_key == entitlement)):
        raise HTTPException(409, "该订单行已有权益登记，请联系工作人员处理原单")
    item.consumed = True
    integration_mode = item.snapshot.get("integration_mode", "assisted")
    initial_status = "accepted" if integration_mode == "sandbox" else "recorded"
    case = ServiceCase(
        session_id=service.id,
        proposal_id=item.id,
        task_id=task.id,
        case_ref=(
            f"SANDBOX-CASE-{uid()[:12].upper()}"
            if integration_mode == "sandbox"
            else f"LOCAL-CASE-{uid()[:12].upper()}"
        ),
        entitlement_key=entitlement,
        status=initial_status,
        integration_mode=integration_mode,
        snapshot=item.snapshot,
        result={
            "provider_status": initial_status,
            "sandbox_manifest_version": (
                get_settings().case_sandbox_manifest_version
                if integration_mode == "sandbox"
                else None
            ),
            "accepted_at": now().isoformat(),
        },
    )
    db.add(case)
    db.flush()
    db.add(
        CaseOperation(
            case_id=case.id,
            status="succeeded",
            confirmation={
                "owner": auth.owner,
                "proposal_hash": item.sha256,
                "at": now().isoformat(),
                "events": [
                    {
                        "event_type": "case_accepted",
                        "status": initial_status,
                        "at": now().isoformat(),
                    }
                ]
                if integration_mode == "sandbox"
                else [],
            },
        )
    )
    task.status = "in_progress"
    task.state = {**task.state, "case_id": case.id, "phase": "waiting_external"}
    task.version += 1
    if integration_mode == "sandbox":
        service.status = "waiting_external"
        service.conversation_status = "waiting_external"
        service.next_action = "赛事沙箱已受理，等待履约状态更新"
        service.automation_outcome = "case_submitted"
    else:
        request_handoff(db, service, "信息已登记，等待工作人员审核办理")
        service.automation_outcome = "case_submitted"
    return case


def cancel_runs(db, service, state="superseded", exclude_job_id=None):
    for job in db.scalars(
        select(Job).where(Job.session_id == service.id, Job.state.in_(["pending", "running"]))
    ):
        if job.id == exclude_job_id:
            continue
        job.state = state
        job.cancel_version += 1
        job.public_stage = "waiting_human" if service.handoff else "finished"
        if job.current_attempt_id:
            attempt = db.get(RunAttempt, job.current_attempt_id)
            if attempt:
                attempt.status = "cancelled"
                attempt.finished_at = now()


def request_handoff(
    db,
    service,
    reason,
    *,
    preserve_job_id=None,
    clear_response=True,
):
    settings = get_settings()
    timestamp = now()
    evidence = facts(db, service)
    packages = list(service.agent_state.get("handoff_packages") or [])[-19:]
    package = {
        "id": f"handoff-{uid()}",
        "version": len(packages) + 1,
        "reason": reason,
        "priority": (
            ((service.agent_state.get("emotion") or {}).get("strategy") or {}).get(
                "queue_priority", 20
            )
        ),
        "facts": {
            status: [
                {
                    "field": item.field,
                    "value": item.value,
                    "source_refs": [source.get("id") for source in item.sources],
                }
                for item in evidence.values()
                if item.status == status
            ]
            for status in ("confirmed", "inferred", "conflict", "missing")
        },
        "pending_tasks": [
            {
                "id": task.id,
                "request_item_id": task.request_item_id
                or task.state.get("request_item_id"),
                "kind": task.kind,
                "status": task.status,
                "missing_fields": task.state.get("missing_fields", []),
            }
            for task in db.scalars(
                select(Task).where(
                    Task.session_id == service.id,
                    Task.status.not_in(TERMINAL),
                )
            )
        ],
        "business_states": [
            {"case_ref": case.case_ref, "status": case.status}
            for case in db.scalars(select(ServiceCase).where(ServiceCase.session_id == service.id))
        ],
        "attachment_refs": list(
            dict.fromkeys(
                source.get("id")
                for item in evidence.values()
                for source in item.sources
                if source.get("id")
            )
        )[:40],
        "evidence_version": service.evidence_version,
        "created_at": timestamp.isoformat(),
    }
    sla = service.agent_state.get("handoff_sla") or {
        "first_response_due_at": (
            timestamp + timedelta(minutes=settings.handoff_first_response_minutes)
        ).isoformat(),
        "resolution_due_at": (
            timestamp + timedelta(minutes=settings.handoff_resolution_minutes)
        ).isoformat(),
        "first_responded_at": None,
        "escalation_level": 0,
    }
    service.handoff = True
    service.handoff_status = "queued"
    service.controller_epoch += 1
    service.status = "waiting_human"
    service.conversation_status = "waiting_human"
    service.next_action = reason
    service.automation_outcome = "escalated"
    service.agent_state = {
        **service.agent_state,
        "response": None if clear_response else service.agent_state.get("response"),
        "handoff_reason": reason,
        "handoff_packages": [*packages, package],
        "active_handoff_package": package,
        "handoff_sla": sla,
    }
    cancel_runs(db, service, exclude_job_id=preserve_job_id)


def closure_allowed(db, service, *, exclude_job_id=None):
    pending_task = db.scalar(
        select(Task.id).where(Task.session_id == service.id, Task.status.not_in(TERMINAL))
    )
    pending_case = db.scalar(
        select(ServiceCase.id).where(
            ServiceCase.session_id == service.id,
            ServiceCase.status.not_in(CASE_TERMINAL),
        )
    )
    pending_approval = db.scalar(
        select(CaseProposal.id).where(
            CaseProposal.session_id == service.id,
            CaseProposal.approval_status == "pending",
            CaseProposal.invalidated.is_(False),
        )
    )
    unknown_op = db.scalar(
        select(CaseOperation.id)
        .join(ServiceCase)
        .where(
            ServiceCase.session_id == service.id,
            CaseOperation.status.in_(OPERATION_UNRESOLVED),
        )
    )
    running_query = select(Job.id).where(
        Job.session_id == service.id,
        Job.state.in_(["pending", "running"]),
    )
    if exclude_job_id:
        running_query = running_query.where(Job.id != exclude_job_id)
    running = db.scalar(running_query)
    handoff_open = service.handoff or service.handoff_status not in HANDOFF_TERMINAL
    return not (
        pending_task
        or pending_case
        or pending_approval
        or unknown_op
        or running
        or handoff_open
    )


def ensure_satisfaction_invitation(service):
    invitation = service.agent_state.get("satisfaction_invitation")
    if isinstance(invitation, dict):
        return invitation if invitation.get("status") == "pending" else None
    invitation = {
        "id": uid(),
        "status": "pending",
        "created_at": now().isoformat(),
    }
    service.agent_state = {
        **service.agent_state,
        "satisfaction_invitation": invitation,
    }
    return invitation


def sop_valid(db, sop, service=None):
    from app.db import Document

    timestamp = now()
    if (
        not sop.reviewed_by
        or sop.reviewed_by == sop.published_by
        or sop.effective_from > timestamp
        or (sop.effective_to and sop.effective_to <= timestamp)
    ):
        return False
    if service:
        evidence = facts(db, service)
        purchase = value(evidence, "verified_purchase", verified=True) or {}
        country = (value(evidence, "country") or purchase.get("country") or "").upper()
        channel = service.agent_state.get("purchase_channel", "")
        if sop.countries and country not in {item.upper() for item in sop.countries}:
            return False
        if sop.channels and channel not in sop.channels:
            return False
    return (
        bool(sop.source_ids)
        and sop.state == "published"
        and all(
            (doc := db.get(Document, source_id))
            and doc.visibility == "public"
            and doc.sha256
            and doc.sha256 == sop.source_hashes.get(source_id)
            for source_id in sop.source_ids
        )
    )


def step_preconditions_met(db, service, step):
    evidence = facts(db, service)
    for condition in step.get("preconditions", []):
        actual = value(evidence, condition["field"])
        operator = condition["operator"]
        expected = condition.get("value")
        if operator == "exists" and actual is None:
            return False
        if operator == "eq" and actual != expected:
            return False
        if operator == "in" and actual not in (expected or []):
            return False
    return True


def find_sops(db, product, query, service=None):
    # SOP symptom lists use reviewed canonical wording, while buyers often use
    # colloquial aliases (for example "充不上电" -> "充电失败"). Expand the query
    # with deterministic fault labels before matching; never ask a model to invent
    # or select an unpublished procedure.
    from app.agent.understanding import analyze_text

    analyzed = analyze_text(query)
    searchable = " ".join(
        [
            query,
            *(
                value
                for candidate in analyzed.fault_candidates
                for value in (candidate.fault_type, candidate.label)
            ),
        ]
    ).casefold()
    return [
        sop
        for sop in db.scalars(select(SOP).where(SOP.product == product, SOP.state == "published"))
        if sop_valid(db, sop, service)
        and any(term.casefold() in searchable for term in sop.symptoms)
    ]
