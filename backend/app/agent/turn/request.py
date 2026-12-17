"""Parse local signals and normalize user requests before persisting a plan."""

import re

from app.agent.domain import sha
from app.agent.emotion import assess_emotion, tone_for
from app.agent.schemas import (
    ControlledProductContext,
    NormalizedFact,
    NormalizedRequest,
    Understanding,
)
from app.agent.turn.materials import (
    bind_visual_evidence,
    visual_attachment_ref,
    visual_attachment_refs,
)
from app.agent.understanding import analyze_text, resolve_routes
from app.response_language import detect_response_language, locale_for_language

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
