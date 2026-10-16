"""Interactive product identification from user-uploaded images.

Two-stage pipeline on top of the existing catalog and vision provider:
1. Local visual retrieval (dHash + histogram) over verified catalog images.
2. A single vision-model call that OCRs the device, reads category cues and
   ranks the local candidates. OCR model numbers are cross-checked against
   the catalog afterwards; anything the model invents is dropped.

The result is either auto-confirmed (high confidence) or a shortlist meant
for a card picker with a free-text supplement box.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.catalog import CatalogUnavailable, find_product, product_profiles
from app.config import get_settings
from app.media import VisualInput
from app.visual_catalog import retrieve_visual_product_candidates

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
            LOCAL_DUPLICATE_BPS
            if local_score >= LOCAL_DUPLICATE_BPS
            else candidate.confidence_bps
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
            merged[product_id] = hit.model_copy(
                update={"confidence_bps": SUPPLEMENT_MATCH_BPS}
            )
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
    image_paths: list[Path], extra_text: str = ""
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
    try:
        local = retrieve_visual_product_candidates(inputs, limit=LOCAL_CANDIDATE_LIMIT)
        local_confidence = {
            item.product_id: item.confidence_bps for item in local if item.product_id
        }
        configured = bool(settings.llm_api_key and settings.llm_identify_model)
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
        "product_category": parsed.product_category,
    }
