"""Interactive product identification from user-uploaded images.

Category-first pipeline on top of the existing catalog and vision provider:
1. Resolve an exact product or product category from user text/confirmation.
2. For a pure image, let a small vision call classify only the broad category.
3. Retrieve local visual candidates only inside that controlled scope.
4. Let a second vision-model call OCR the device and rank only those candidates.

The result is either auto-confirmed (high confidence) or a shortlist meant
for a card picker with a free-text supplement box.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.catalog import CatalogUnavailable, find_product, product_profiles
from app.config import get_settings
from app.media import VisualInput
from app.product_scope import (
    catalog_categories,
    category_options,
    resolve_product_scope,
    scope_from_visual_categories,
)
from app.visual_catalog import retrieve_visual_product_candidates

log = logging.getLogger(__name__)

AUTO_CONFIRM_BPS = 8500
# Auto-confirm additionally requires a clear lead over the runner-up: without
# it a visually ambiguous photo picks the wrong sibling product silently.
AUTO_CONFIRM_MARGIN_BPS = 400
MAX_CARD_CANDIDATES = 4
LOCAL_CANDIDATE_LIMIT = 8
OCR_MATCH_BPS = 9500
# The user typing a model number outranks every image-based signal.
SUPPLEMENT_MATCH_BPS = 10000
# Local dHash+histogram similarity is inflated (wrong products still score
# ~9500+), so it only overrides the vision model on a near-duplicate match.
LOCAL_DUPLICATE_BPS = 9900
# Candidates only the local index found (the vision model skipped them) are
# still offered in the picker, but damped so they cannot auto-confirm.
LOCAL_ONLY_DISCOUNT = 0.85

_IDENTIFY_PROMPT = (
    "You are identifying an eufy product from user photos. Return ONLY compact JSON: "
    '{"observed_text": string or null, "product_category": string or null, '
    '"ranking": [{"product_id": string, "confidence_bps": 0-10000}]} '
    "observed_text = text visibly printed on the device (model numbers like T2080, names). "
    "ranking = pick ONLY from the candidate list provided, ordered by visual match, "
    "each product_id at most once. "
    "Empty ranking if the images show no eufy product. User text has higher priority than "
    "visual similarity: never rank an image candidate above an explicitly stated model or "
    "product type. Use the image only to supplement details or resolve text ambiguity."
)

_CATEGORY_PROMPT = (
    "Classify only the broad eufy product category visible in the user photos. "
    "Identify the primary powered host device or system being serviced, even when the user "
    "holds a detached part in the foreground. Treat brushes, covers, filters, cables, trays, "
    "and other detachable parts as clues to the host device, not as Accessories, whenever a "
    "host device or its base is visible anywhere in the image. Choose Accessories only when "
    "no host device is visible and the accessory itself is clearly the support target. "
    "If the image is an invoice, receipt, or order document, classify the category of the "
    "eufy product named on it (document text is valid evidence) instead of returning empty. "
    "Return ONLY compact JSON: "
    '{"ranking": [{"category": string, "confidence_bps": 0-10000, '
    '"visual_cues": [string]}]}. '
    "Return at most three ranked entries and use category values ONLY from the allowed "
    "category list. Do not identify a concrete model. visual_cues must be directly visible "
    "shape or component evidence. Return an empty ranking only when the image contains no "
    "eufy product and no eufy product name either."
)


class IdentifyCandidate(BaseModel):
    product_id: str
    name: str
    model: str
    category: str
    confidence_bps: int = Field(ge=0, le=10000)


class ProductIdentification(BaseModel):
    """Schema the vision model must satisfy."""

    observed_text: str | None = None
    product_category: str | None = None
    features: list[str] = Field(default_factory=list)
    candidates: list[IdentifyCandidate] = Field(default_factory=list)


class ProductCategoryIdentification(BaseModel):
    ranking: list[dict[str, Any]] = Field(default_factory=list)


async def _vlm_category(inputs: list[VisualInput]) -> ProductCategoryIdentification:
    """First lightweight vision call: classify a broad controlled category only."""

    settings = get_settings()
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": _CATEGORY_PROMPT
            + "\nAllowed categories: "
            + json.dumps(
                [{"value": key, "label": label} for key, label in category_options().items()],
                ensure_ascii=False,
            ),
        }
    ]
    for item in inputs:
        data = base64.b64encode(item.path.read_bytes()).decode()
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}
        )
    payload = {
        "model": settings.llm_identify_model,
        "temperature": 0,
        "max_tokens": 512,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": content}],
    }
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.post(
            f"{settings.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json=payload,
            timeout=settings.llm_identify_timeout,
        )
        response.raise_for_status()
        raw = response.json()["choices"][0]["message"]["content"] or ""
    return ProductCategoryIdentification.model_validate(json.loads(raw))


async def _vlm_identify(
    inputs: list[VisualInput],
    candidates: list[Any],
    extra_text: str,
) -> ProductIdentification:
    """Single lightweight vision call on a non-thinking model.

    Keeps the interactive picker fast: no session machinery, no retries, a
    tight timeout, and images already downscaled by _visual_inputs.
    """
    settings = get_settings()
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": _IDENTIFY_PROMPT
            + "\nUser supplement: "
            + (extra_text or "none")
            + "\nCandidates: "
            + json.dumps(candidates, ensure_ascii=False),
        }
    ]
    for item in inputs:
        data = base64.b64encode(item.path.read_bytes()).decode()
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}
        )
    payload = {
        "model": settings.llm_identify_model,
        "temperature": 0,
        "max_tokens": 1024,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": content}],
    }
    # trust_env=False: the sandbox proxy variables point at a dead proxy and
    # would turn every call into a connect timeout.
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.post(
            f"{settings.llm_base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json=payload,
            timeout=settings.llm_identify_timeout,
        )
        response.raise_for_status()
        raw = response.json()["choices"][0]["message"]["content"] or ""
    data = json.loads(raw)
    ranking = {}
    for entry in data.get("ranking") or []:
        product_id = str(entry.get("product_id") or "")
        if product_id:
            ranking[product_id] = max(
                ranking.get(product_id, 0), int(entry.get("confidence_bps") or 0)
            )
    return ProductIdentification(
        observed_text=data.get("observed_text"),
        product_category=data.get("product_category"),
        candidates=[
            IdentifyCandidate(
                product_id=product_id,
                name="",
                model="",
                category="",
                confidence_bps=min(10000, max(0, score)),
            )
            for product_id, score in ranking.items()
        ],
    )


def _downscale(path: Path) -> Path:
    """Shrink identification inputs to 800px: keeps VLM latency around 5s
    instead of timing out on 1600px uploads (qwen-max is sensitive to size)."""
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((800, 800), Image.Resampling.LANCZOS)
            target = path.with_name(f"{path.stem}-small.jpg")
            image.convert("RGB").save(target, format="JPEG", quality=80)
        return target
    except (OSError, ValueError):
        return path


def _visual_inputs(paths: list[Path]) -> list[VisualInput]:
    inputs = []
    for index, path in enumerate(paths[:3]):
        small = _downscale(path)
        inputs.append(
            VisualInput(
                id=f"identify-{index}",
                source_attachment_id=f"identify-{index}",
                path=small,
                mime="image/jpeg",
                sha256="",
            )
        )
    return inputs


def _model_number_hits(text: str) -> dict[str, str]:
    """Map model numbers found in OCR text to their catalog product_id."""
    hits: dict[str, str] = {}
    if not text:
        return hits
    haystack = re.sub(r"\s+", " ", text).upper()
    for product in product_profiles():
        model = str(product.get("model_number") or "").strip().upper()
        if model and model in haystack:
            hits[model] = str(product.get("product_id") or "")
    return hits


def _catalog_entry(product_id: str) -> dict[str, Any] | None:
    try:
        return find_product(product_id)
    except CatalogUnavailable:
        return None


def _merged_candidates(
    parsed: ProductIdentification,
    local_confidence: dict[str, int],
    extra_text: str,
) -> list[IdentifyCandidate]:
    merged: dict[str, IdentifyCandidate] = {}
    for candidate in parsed.candidates:
        entry = _catalog_entry(candidate.product_id) if candidate.product_id else None
        if not entry:
            continue
        product_id = str(entry["product_id"])
        local_score = local_confidence.get(product_id, 0)
        confidence = (
            LOCAL_DUPLICATE_BPS if local_score >= LOCAL_DUPLICATE_BPS else candidate.confidence_bps
        )
        merged[product_id] = IdentifyCandidate(
            product_id=product_id,
            name=str(entry.get("product_name") or product_id),
            model=str(entry.get("model_number") or ""),
            category=str(entry.get("first_category") or ""),
            confidence_bps=min(10000, confidence),
        )
    # Local retrieval candidates the model skipped still matter for the picker.
    for product_id, confidence in local_confidence.items():
        if product_id in merged:
            continue
        entry = _catalog_entry(product_id)
        if not entry:
            continue
        merged[product_id] = IdentifyCandidate(
            product_id=product_id,
            name=str(entry.get("product_name") or product_id),
            model=str(entry.get("model_number") or ""),
            category=str(entry.get("first_category") or ""),
            confidence_bps=(
                LOCAL_DUPLICATE_BPS
                if confidence >= LOCAL_DUPLICATE_BPS
                else min(10000, round(confidence * LOCAL_ONLY_DISCOUNT))
            ),
        )
    # OCR of the device label beats everything else.
    for model, product_id in _model_number_hits(parsed.observed_text or "").items():
        if not product_id or product_id not in merged:
            entry = _catalog_entry(product_id) if product_id else None
            if not entry:
                continue
            merged[product_id] = IdentifyCandidate(
                product_id=product_id,
                name=str(entry.get("product_name") or model),
                model=model,
                category=str(entry.get("first_category") or ""),
                confidence_bps=OCR_MATCH_BPS,
            )
        else:
            hit = merged[product_id]
            merged[product_id] = hit.model_copy(update={"confidence_bps": OCR_MATCH_BPS})
    # A user-supplied model number is the most decisive evidence: text outranks
    # OCR, visual-model ranking and local image similarity.
    text_matches = _model_number_hits(extra_text)
    for model, product_id in text_matches.items():
        if product_id in merged:
            hit = merged[product_id]
            merged[product_id] = hit.model_copy(update={"confidence_bps": SUPPLEMENT_MATCH_BPS})
        else:
            entry = _catalog_entry(product_id) if product_id else None
            if not entry:
                continue
            merged[product_id] = IdentifyCandidate(
                product_id=product_id,
                name=str(entry.get("product_name") or model),
                model=model,
                category=str(entry.get("first_category") or ""),
                confidence_bps=SUPPLEMENT_MATCH_BPS,
            )
    # One explicit model number is decisive even when an unrelated image is a
    # near-duplicate catalog match. Keep a full auto-confirm margin over every
    # conflicting visual candidate; multiple typed models remain a choice.
    explicit_product_ids = {product_id for product_id in text_matches.values() if product_id}
    if len(explicit_product_ids) == 1:
        explicit_product_id = next(iter(explicit_product_ids))
        for product_id, candidate in list(merged.items()):
            if product_id == explicit_product_id:
                continue
            merged[product_id] = candidate.model_copy(
                update={
                    "confidence_bps": min(
                        candidate.confidence_bps,
                        SUPPLEMENT_MATCH_BPS - AUTO_CONFIRM_MARGIN_BPS,
                    )
                }
            )
    ranked = sorted(
        merged.values(),
        key=lambda item: (-item.confidence_bps, item.model, item.product_id),
    )
    return ranked[:MAX_CARD_CANDIDATES]


async def identify_products(
    image_paths: list[Path], extra_text: str = "", product_category: str | None = None
) -> dict[str, Any]:
    """Identify the product shown in the given images.

    Returns {"status": auto|choice|none, "candidates": [...],
    "observed_text": str, "product_category": str}.
    """
    settings = get_settings()
    inputs = _visual_inputs(image_paths)
    if not inputs:
        return {
            "status": "none",
            "candidates": [],
            "observed_text": None,
            "product_category": None,
        }
    explicit_hits = _model_number_hits(extra_text)
    explicit_product_number = next(iter(explicit_hits), None) if len(explicit_hits) == 1 else None
    scope = resolve_product_scope(
        extra_text,
        resolved_product_number=explicit_product_number,
        confirmed_category=product_category,
    )
    if scope.status == "exact_product":
        entry = _catalog_entry(scope.product_numbers[0])
        if entry:
            for item in inputs:
                if item.path.name.endswith("-small.jpg"):
                    item.path.unlink(missing_ok=True)
            candidate = IdentifyCandidate(
                product_id=str(entry.get("product_id") or ""),
                name=str(entry.get("product_name") or scope.product_numbers[0]),
                model=scope.product_numbers[0],
                category=str(entry.get("first_category") or ""),
                confidence_bps=SUPPLEMENT_MATCH_BPS,
            )
            return {
                "status": "auto",
                "candidates": [candidate.model_dump()],
                "observed_text": None,
                "product_category": candidate.category,
                "category_options": [],
            }
    configured = bool(settings.llm_api_key and settings.llm_identify_model)
    if scope.status == "needs_category" and configured:
        try:
            category_result = await _vlm_category(inputs)
            allowed = set(catalog_categories())
            if not category_result.ranking:
                log.info(
                    "vlm_category returned empty ranking; falling back to category card"
                )
            scope = scope_from_visual_categories(
                (
                    str(item.get("category") or ""),
                    int(item.get("confidence_bps") or 0),
                )
                for item in category_result.ranking
                if str(item.get("category") or "") in allowed
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.info("vlm_category failed (%s); falling back to category card", exc)
    if scope.status == "needs_category":
        for item in inputs:
            if item.path.name.endswith("-small.jpg"):
                item.path.unlink(missing_ok=True)
        return {
            "status": "category",
            "candidates": [],
            "observed_text": None,
            "product_category": None,
            "category_options": [
                {"value": key, "label": label} for key, label in category_options().items()
            ],
        }
    try:
        local = retrieve_visual_product_candidates(
            inputs,
            limit=LOCAL_CANDIDATE_LIMIT,
            categories=scope.categories,
            product_numbers=scope.product_numbers,
        )
        local_confidence = {
            item.product_id: item.confidence_bps for item in local if item.product_id
        }
        parsed = ProductIdentification()
        if configured:
            try:
                parsed = await _vlm_identify(
                    inputs,
                    [
                        {
                            "product_id": item.product_id,
                            "product_number": item.product_number,
                            "product_name": item.product_name,
                            "category": item.category,
                        }
                        for item in local
                    ],
                    extra_text,
                )
            except (httpx.HTTPError, ValueError, KeyError):
                # Network/parse failure: fall back to local retrieval only.
                parsed = ProductIdentification()
        candidates = _merged_candidates(parsed, local_confidence, extra_text)
    finally:
        # Remove downscaled copies next to the caller's temp files.
        for item in inputs:
            if item.path.name.endswith("-small.jpg"):
                item.path.unlink(missing_ok=True)
    status = "none"
    if candidates:
        top = candidates[0].confidence_bps
        runner_up = candidates[1].confidence_bps if len(candidates) > 1 else 0
        if top >= AUTO_CONFIRM_BPS and top - runner_up >= AUTO_CONFIRM_MARGIN_BPS:
            status = "auto"
        else:
            status = "choice"
    return {
        "status": status,
        "candidates": [item.model_dump() for item in candidates],
        "observed_text": parsed.observed_text,
        "product_category": scope.categories[0] if len(scope.categories) == 1 else None,
        "category_options": [],
    }
