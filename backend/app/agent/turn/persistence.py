"""Apply evidence, product decisions and the task plan in one transaction."""

import re

from sqlalchemy import select

from app.agent.domain import (
    facts,
    grant_for,
    invalidate_product,
    known_product,
    put_fact,
    request_handoff,
    sha,
    value,
)
from app.agent.emotion import advance_emotion_state
from app.agent.parts import assess_part_evidence
from app.agent.runtime import StaleRun
from app.agent.schemas import IntentCandidate
from app.agent.task_graph import TaskPlanError, persist_task_plan
from app.agent.turn.materials import (
    bind_visual_evidence,
    visual_attachment_ref,
    visual_attachment_refs,
    visual_clarification_required,
)
from app.agent.turn.request import SMALL_TALK_PATTERNS, normalize_request
from app.agent.turn_context import active_tasks
from app.config import get_settings
from app.db import Job, Service, SessionLocal


def persist_turn(runtime, state, turn, intake):
    source_id = state["source_message_id"]
    content = turn["content"]
    history = turn["history"]
    product_was_missing = turn["product_was_missing"]
    parsed = intake.parsed
    emotion = intake.emotion
    images = intake.images
    material_analyses = intake.material_analyses
    media_issues = intake.media_issues
    product_scope = intake.product_scope
    product_visual_images = intake.product_visual_images
    purchase_proof_refs = intake.purchase_proof_refs
    understanding_source = intake.understanding_source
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
        pn = resolution.product_number if resolution and resolution.status == "resolved" else None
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
                purchase_proof_refs[0] if document_resolved and purchase_proof_refs else source_id,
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
                source_id,
                kind="model_inference",
                status="inferred",
                confidence_bps=parsed.field_confidences_bps.get("product", 5000),
                confidence_method=get_settings().gate_calibration_version,
            )
        material_source_ref = purchase_proof_refs[0] if purchase_proof_refs else source_id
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
                    "observation_id": f"text-{sha([source_id, index, text])[:24]}",
                    "observation_type": "fault_area",
                    "region_label": "",
                    "description": text,
                    "quality": "clear",
                    "confidence_bps": parsed.field_confidences_bps.get("observations", 5000),
                    "attachment_ref": source_id,
                }
                for index, text in enumerate(parsed.observations)
            ] + [item.model_dump() for item in visual_evidence]
            put_fact(
                db,
                service,
                "visual_observations",
                combined,
                visual_attachment_ref(images[0]) if images else source_id,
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
                visual_candidates.get("attachment_refs", [source_id])[0],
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
                source_id,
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
            source_id,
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
            source_message_id=source_id,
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
                source_message_id=source_id,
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
                    "source_message_id": source_id,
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

    return normalized, awaiting_product_confirmation, product_confirmed_this_turn, service
