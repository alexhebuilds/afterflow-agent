"""Understand the message, reconcile media and choose any missing input."""

import asyncio
from dataclasses import dataclass

from app.agent.clarification import can_ask_clarification
from app.agent.domain import sha
from app.agent.emotion import assess_emotion, merge_model_tone, tone_for
from app.agent.orchestration import IntentCheck, route_turn
from app.agent.provider import ProviderError
from app.agent.schemas import (
    ClarificationRequest,
    EmotionAssessment,
    MaterialAnalysis,
    ProductResolution,
    Understanding,
    VisualProductCandidate,
)
from app.agent.turn.materials import (
    _DOCUMENT_PRODUCT_AUTO_RESOLVE_BPS,
    _PURCHASE_PROOF_AUTO_RESOLVE_BPS,
    _accessory_item_name,
    _document_product_text,
    _fallback_material_intake,
    _normalize_document_materials,
    _prefer_compact_material_intake,
    visual_attachment_refs,
)
from app.agent.turn.persistence import persist_turn
from app.agent.turn.questions import CLARIFY_INSTRUCTION, select_clarification
from app.agent.understanding import analyze_text, enrich_understanding
from app.asr import TranscriptionError, transcribe
from app.catalog import CatalogUnavailable
from app.config import get_settings
from app.db import SessionLocal
from app.media import prepare_visual_inputs
from app.product_scope import (
    ProductScope,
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
from app.response_language import locale_for_language, normalize_language


@dataclass(slots=True)
class Intake:
    parsed: Understanding
    emotion: EmotionAssessment
    images: list
    material_analyses: list[MaterialAnalysis]
    media_issues: list
    product_scope: ProductScope
    product_visual_images: list
    purchase_proof_refs: list[str]
    understanding_source: str


async def read_turn(
    turn, runtime, *, structured, local_understanding, retrieve_visual_product_candidates
):
    content = turn["content"]
    voice_acoustic = turn["voice_acoustic"]
    known = turn["known"]
    history = turn["history"]
    product_context = turn["product_context"]
    task_context = turn["task_context"]
    care_context = turn["care_context"]
    media_items = turn["media_items"]
    prior_product_scope = turn["prior_product_scope"]
    prepared_media = prepare_visual_inputs(media_items)
    images = list(prepared_media.inputs)
    media_issues = list(prepared_media.issues)
    settings = get_settings()
    understanding_configured = bool(
        settings.llm_api_key and (settings.llm_understand_model or settings.llm_model)
    )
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
    route = route_turn(
        local,
        enabled=understanding_configured,
        ambiguous=deterministic_product_clarification,
        has_media=bool(media_items or voice_acoustic),
        has_context=bool(task_context or history or known or len(content) > 120),
        compact=_prefer_compact_material_intake(content, images),
        classifier=settings.llm_classify_model,
    )
    if route == "classify":
        try:
            check = await structured(
                IntentCheck,
                "Classify a single read-only usage or troubleshooting question. "
                "Choose other for multiple requests, safety, handoff, orders, policy, "
                "complaints, missing context or any requested action.",
                {"message": content},
                runtime,
                role="classify",
            )
            if check.accepts(local.intents[0].intent):
                parsed = local
                understanding_source = "classifier_and_deterministic"
            else:
                route = "full"
        except ProviderError:
            route = "full"
    if route in {"material", "full"}:
        if route == "material":
            try:
                parsed = await _fallback_material_intake(
                    parsed,
                    content=content,
                    images=model_images,
                    runtime=runtime,
                    structured=structured,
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
                            structured=structured,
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
        text for text in document_product_names if not _accessory_item_name(text)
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
                and resolved_candidate.product_number.upper() == resolved_document_product.upper()
            )
            document_candidates = (
                resolved_candidates
                if auto_resolved_document_product
                else high_confidence_candidates or resolved_candidates
            )
            existing_numbers = {item.product_number.upper() for item in parsed.product_candidates}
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
    return Intake(
        parsed=parsed,
        emotion=emotion,
        images=images,
        material_analyses=material_analyses,
        media_issues=media_issues,
        product_scope=product_scope,
        product_visual_images=product_visual_images,
        purchase_proof_refs=purchase_proof_refs,
        understanding_source=understanding_source,
    )


async def understand(
    state,
    turn,
    runtime,
    *,
    configured,
    structured,
    local_understanding,
    retrieve_visual_product_candidates,
):
    intake = await read_turn(
        turn,
        runtime,
        structured=structured,
        local_understanding=local_understanding,
        retrieve_visual_product_candidates=retrieve_visual_product_candidates,
    )
    normalized, awaiting_product_confirmation, product_confirmed_this_turn, service = persist_turn(
        runtime, state, turn, intake
    )
    parsed = intake.parsed
    result = {
        "understanding": parsed.model_dump(),
        "normalized_request": normalized.model_dump(),
        "understanding_source": intake.understanding_source,
        "stop": parsed.safety or parsed.human_requested,
    }
    if result["stop"]:
        return result
    content, known = turn["content"], turn["known"]
    # Model-driven minimal clarification (clarify.v1): when understanding
    # identified missing free-text fields and no deterministic guard is
    # waiting, ask for the single most important one before dispatch.
    pending_clarification = None
    if (
        configured
        and parsed.missing_info
        and not awaiting_product_confirmation
        and not (intake.images and intake.product_scope.status == "needs_category")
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
        pending_clarification = select_clarification(
            service.id, result["understanding"], clarification, "understanding"
        )
    result["awaiting_product_confirmation"] = awaiting_product_confirmation
    audit = {
        "understanding_sha256": sha(result["understanding"]),
        "normalized_request_sha256": sha(result["normalized_request"]),
        "understanding_source": intake.understanding_source,
        "stop": False,
        "awaiting_product_confirmation": awaiting_product_confirmation,
    }
    if pending_clarification:
        result["pending_clarification"] = pending_clarification
        audit["pending_clarification"] = True
        recovery = {"resume_from": "dispatch", "safe_after": "clarify"}
    else:
        result["product_confirmed_this_turn"] = product_confirmed_this_turn
        recovery = {
            "resume_from": "respond" if awaiting_product_confirmation else "dispatch",
            "safe_after": "understand",
        }
    runtime.complete("understand", audit, recovery=recovery, graph_state={**state, **result})
    return result
