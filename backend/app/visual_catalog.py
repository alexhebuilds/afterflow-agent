"""Local visual candidate retrieval over verified catalog images."""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageOps

from app.agent.schemas import VisualProductCandidate
from app.catalog import ProductImageUnavailable, product_image, product_profiles
from app.media import VisualInput

RETRIEVAL_VERSION = "catalog-rgb-dhash.v1"


@lru_cache(maxsize=1024)
def _descriptor(path_value: str, modified_ns: int) -> tuple[tuple[float, ...], int, float]:
    del modified_ns
    with Image.open(path_value) as source:
        # JPEG decoders can subsample while reading instead of expanding a
        # multi-megapixel catalog asset only to shrink it to 32x32 below.
        source.draft("RGB", (64, 64))
        image = ImageOps.exif_transpose(source).convert("RGB")
        aspect = image.width / max(1, image.height)
        histogram_image = image.resize((32, 32), Image.Resampling.BILINEAR)
        histogram = [0.0] * 64
        for red, green, blue in histogram_image.get_flattened_data():
            bucket = (red // 64) * 16 + (green // 64) * 4 + blue // 64
            histogram[bucket] += 1
        norm = math.sqrt(sum(value * value for value in histogram)) or 1.0
        normalized = tuple(value / norm for value in histogram)
        gray = image.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
        pixels = list(gray.get_flattened_data())
        difference_hash = 0
        for row in range(8):
            for column in range(8):
                left = pixels[row * 9 + column]
                right = pixels[row * 9 + column + 1]
                difference_hash = (difference_hash << 1) | int(left > right)
    return normalized, difference_hash, aspect


def _similarity(left, right) -> int:
    left_histogram, left_hash, left_aspect = left
    right_histogram, right_hash, right_aspect = right
    histogram_score = sum(a * b for a, b in zip(left_histogram, right_histogram, strict=True))
    hash_score = 1.0 - ((left_hash ^ right_hash).bit_count() / 64)
    aspect_score = math.exp(-abs(math.log(max(0.05, left_aspect) / max(0.05, right_aspect))))
    combined = 0.62 * histogram_score + 0.28 * hash_score + 0.10 * aspect_score
    return max(0, min(10000, round(combined * 10000)))


def _input_descriptor(item: VisualInput):
    return _descriptor(str(item.path), item.path.stat().st_mtime_ns)


def retrieve_visual_product_candidates(
    inputs: list[VisualInput],
    limit: int = 5,
    *,
    categories: tuple[str, ...] | list[str] = (),
    product_numbers: tuple[str, ...] | list[str] = (),
) -> list[VisualProductCandidate]:
    if not inputs:
        return []
    allowed_categories = {item for item in categories if item}
    allowed_products = {item.strip().upper() for item in product_numbers if item}
    query_descriptors = [_input_descriptor(item) for item in inputs[:3]]
    evidence_refs = list(dict.fromkeys(item.source_attachment_id for item in inputs))
    ranked = []
    for product in product_profiles():
        product_number = str(product.get("model_number") or "").strip().upper()
        if not product_number:
            continue
        category = str(product.get("first_category") or "").strip()
        if allowed_products and product_number not in allowed_products:
            continue
        if not allowed_products and allowed_categories and category not in allowed_categories:
            continue
        try:
            path, _ = product_image(product)
            catalog_descriptor = _descriptor(str(path), path.stat().st_mtime_ns)
        except (OSError, ProductImageUnavailable):
            continue
        score = max(
            _similarity(query_descriptor, catalog_descriptor)
            for query_descriptor in query_descriptors
        )
        ranked.append(
            VisualProductCandidate(
                product_number=product_number,
                product_id=str(product.get("product_id") or "") or None,
                product_name=str(product.get("product_name") or product_number),
                category=category,
                confidence_bps=score,
                matched_terms=[],
                evidence_refs=evidence_refs[:12],
                retrieval_version=RETRIEVAL_VERSION,
                visual_cues=["catalog_image_similarity"],
            )
        )
    ranked.sort(key=lambda item: (-item.confidence_bps, item.product_number))
    return ranked[:limit]
