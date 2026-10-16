"""Category-scoped visual embedding retrieval over verified catalog images."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from app.agent.schemas import VisualProductCandidate
from app.catalog import ProductImageUnavailable, product_image, product_images, product_profiles
from app.config import get_settings
from app.media import VisualInput

EMBEDDING_RETRIEVAL_VERSION = "catalog-dinov2-small.v1"
FALLBACK_RETRIEVAL_VERSION = "catalog-rgb-dhash.v1-fallback"
BACKEND_ROOT = Path(__file__).resolve().parents[1]

log = logging.getLogger(__name__)
_embedder_lock = threading.Lock()
_index_lock = threading.Lock()
_processor = None
_model = None
_model_device = "cpu"
_index_fingerprint = ""
_index_vectors: dict[str, np.ndarray] = {}
_fallback_reported = False


class VisualEmbeddingUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class _CatalogSource:
    product_number: str
    paths: tuple[Path, ...]
    sha256s: tuple[str, ...]


def _resolve(path_value: str) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else BACKEND_ROOT / path


def _load_embedder():
    global _model, _model_device, _processor
    if _model is not None and _processor is not None:
        return _processor, _model, _model_device
    with _embedder_lock:
        if _model is not None and _processor is not None:
            return _processor, _model, _model_device
        try:
            import torch
            from transformers import AutoImageProcessor, AutoModel

            settings = get_settings()
            requested_device = settings.visual_embedding_device
            device = (
                requested_device
                if requested_device != "cuda" or torch.cuda.is_available()
                else "cpu"
            )
            processor = AutoImageProcessor.from_pretrained(
                settings.visual_embedding_model,
                local_files_only=settings.visual_embedding_local_files_only,
            )
            model = AutoModel.from_pretrained(
                settings.visual_embedding_model,
                local_files_only=settings.visual_embedding_local_files_only,
            )
            model.eval().to(device)
        except Exception as exc:
            raise VisualEmbeddingUnavailable("visual embedding model unavailable") from exc
        _processor = processor
        _model = model
        _model_device = device
    return _processor, _model, _model_device


def _encode_image_paths(paths: list[Path]) -> np.ndarray:
    if not paths:
        return np.empty((0, 0), dtype=np.float32)
    try:
        import torch
        import torch.nn.functional as functional

        processor, model, device = _load_embedder()
        batches = []
        batch_size = get_settings().visual_embedding_batch_size
        for offset in range(0, len(paths), batch_size):
            images = []
            for path in paths[offset : offset + batch_size]:
                with Image.open(path) as source:
                    images.append(ImageOps.exif_transpose(source).convert("RGB"))
            inputs = processor(images=images, return_tensors="pt")
            inputs = {
                key: value.to(device) if hasattr(value, "to") else value
                for key, value in inputs.items()
            }
            with torch.inference_mode():
                output = model(**inputs)
                vectors = functional.normalize(
                    output.last_hidden_state[:, 0, :].float(),
                    p=2,
                    dim=1,
                )
            batches.append(vectors.cpu().numpy().astype(np.float32, copy=False))
        return np.concatenate(batches, axis=0)
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise VisualEmbeddingUnavailable("visual embedding failed") from exc


def _catalog_sources() -> tuple[_CatalogSource, ...]:
    sources = []
    for product in product_profiles():
        product_number = str(product.get("model_number") or "").strip().upper()
        if not product_number:
            continue
        images = product_images(product)
        if not images:
            continue
        sources.append(
            _CatalogSource(
                product_number=product_number,
                paths=tuple(item[0] for item in images),
                sha256s=tuple(item[2] for item in images),
            )
        )
    return tuple(sources)


def _catalog_fingerprint(sources: tuple[_CatalogSource, ...]) -> str:
    payload = {
        "model": get_settings().visual_embedding_model,
        "assets": [[source.product_number, *source.sha256s] for source in sources],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _cache_path() -> Path:
    model_hash = hashlib.sha256(get_settings().visual_embedding_model.encode()).hexdigest()[:12]
    return _resolve(get_settings().visual_embedding_cache_dir) / f"catalog-{model_hash}.npz"


def _read_cached_index(path: Path, fingerprint: str) -> dict[str, np.ndarray] | None:
    try:
        with np.load(path, allow_pickle=False) as stored:
            cached_fingerprint = str(stored["fingerprint"][0])
            product_numbers = stored["product_numbers"].astype(str).tolist()
            vectors = stored["vectors"].astype(np.float32, copy=False)
    except (OSError, KeyError, ValueError):
        return None
    if cached_fingerprint != fingerprint or len(product_numbers) != len(vectors):
        return None
    return dict(zip(product_numbers, vectors, strict=True))


def _write_cached_index(
    path: Path,
    fingerprint: str,
    vectors: dict[str, np.ndarray],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    product_numbers = sorted(vectors)
    matrix = np.stack([vectors[item] for item in product_numbers]).astype(np.float32)
    temporary = path.with_suffix(".tmp.npz")
    np.savez_compressed(
        temporary,
        fingerprint=np.asarray([fingerprint]),
        product_numbers=np.asarray(product_numbers),
        vectors=matrix,
    )
    temporary.replace(path)


def _build_catalog_index(sources: tuple[_CatalogSource, ...]) -> dict[str, np.ndarray]:
    flat_paths = [path for source in sources for path in source.paths]
    encoded = _encode_image_paths(flat_paths)
    vectors: dict[str, np.ndarray] = {}
    offset = 0
    for source in sources:
        count = len(source.paths)
        vector = encoded[offset : offset + count].mean(axis=0)
        norm = float(np.linalg.norm(vector)) or 1.0
        vectors[source.product_number] = (vector / norm).astype(np.float32)
        offset += count
    return vectors


def _catalog_embedding_index() -> dict[str, np.ndarray]:
    global _index_fingerprint, _index_vectors
    sources = _catalog_sources()
    if not sources:
        raise VisualEmbeddingUnavailable("catalog has no verified images")
    fingerprint = _catalog_fingerprint(sources)
    if _index_fingerprint == fingerprint and _index_vectors:
        return _index_vectors
    with _index_lock:
        if _index_fingerprint == fingerprint and _index_vectors:
            return _index_vectors
        cached = _read_cached_index(_cache_path(), fingerprint)
        vectors = cached if cached is not None else _build_catalog_index(sources)
        if cached is None:
            _write_cached_index(_cache_path(), fingerprint, vectors)
        _index_fingerprint = fingerprint
        _index_vectors = vectors
    return _index_vectors


def warm_visual_catalog() -> dict[str, int | str]:
    """Load the model and persistent catalog vectors before the first buyer request."""

    if not get_settings().visual_embedding_enabled:
        return {"status": "disabled", "products": 0}
    _load_embedder()
    vectors = _catalog_embedding_index()
    return {
        "status": "ready",
        "products": len(vectors),
        "version": EMBEDDING_RETRIEVAL_VERSION,
    }


def _embedding_candidates(
    inputs: list[VisualInput],
    *,
    allowed_categories: set[str],
    allowed_products: set[str],
) -> list[VisualProductCandidate]:
    index = _catalog_embedding_index()
    query_vectors = _encode_image_paths([item.path for item in inputs[:3]])
    evidence_refs = list(dict.fromkeys(item.source_attachment_id for item in inputs))
    ranked = []
    for product in product_profiles():
        product_number = str(product.get("model_number") or "").strip().upper()
        category = str(product.get("first_category") or "").strip()
        vector = index.get(product_number)
        if vector is None:
            continue
        if allowed_products and product_number not in allowed_products:
            continue
        if not allowed_products and allowed_categories and category not in allowed_categories:
            continue
        similarity = float(np.max(query_vectors @ vector))
        ranked.append(
            VisualProductCandidate(
                product_number=product_number,
                product_id=str(product.get("product_id") or "") or None,
                product_name=str(product.get("product_name") or product_number),
                category=category,
                confidence_bps=max(0, min(10000, round(similarity * 10000))),
                matched_terms=[],
                evidence_refs=evidence_refs[:12],
                retrieval_version=EMBEDDING_RETRIEVAL_VERSION,
                visual_cues=["catalog_visual_embedding_similarity"],
            )
        )
    return ranked


@lru_cache(maxsize=1024)
def _fallback_descriptor(path_value: str, modified_ns: int) -> tuple[tuple[float, ...], int, float]:
    del modified_ns
    with Image.open(path_value) as source:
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


def _fallback_similarity(left, right) -> int:
    left_histogram, left_hash, left_aspect = left
    right_histogram, right_hash, right_aspect = right
    histogram_score = sum(a * b for a, b in zip(left_histogram, right_histogram, strict=True))
    hash_score = 1.0 - ((left_hash ^ right_hash).bit_count() / 64)
    aspect_score = math.exp(-abs(math.log(max(0.05, left_aspect) / max(0.05, right_aspect))))
    combined = 0.62 * histogram_score + 0.28 * hash_score + 0.10 * aspect_score
    return max(0, min(10000, round(combined * 10000)))


def _fallback_candidates(
    inputs: list[VisualInput],
    *,
    allowed_categories: set[str],
    allowed_products: set[str],
) -> list[VisualProductCandidate]:
    query_descriptors = [
        _fallback_descriptor(str(item.path), item.path.stat().st_mtime_ns) for item in inputs[:3]
    ]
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
            catalog_descriptor = _fallback_descriptor(str(path), path.stat().st_mtime_ns)
        except (OSError, ProductImageUnavailable):
            continue
        score = max(
            _fallback_similarity(query_descriptor, catalog_descriptor)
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
                retrieval_version=FALLBACK_RETRIEVAL_VERSION,
                visual_cues=["catalog_image_similarity_fallback"],
            )
        )
    return ranked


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
    settings = get_settings()
    ranked = []
    if settings.visual_embedding_enabled:
        try:
            ranked = _embedding_candidates(
                inputs,
                allowed_categories=allowed_categories,
                allowed_products=allowed_products,
            )
        except VisualEmbeddingUnavailable as exc:
            global _fallback_reported
            if not _fallback_reported:
                log.warning("Visual embedding unavailable; using legacy fallback: %s", exc)
                _fallback_reported = True
    if not ranked:
        ranked = _fallback_candidates(
            inputs,
            allowed_categories=allowed_categories,
            allowed_products=allowed_products,
        )
    ranked.sort(key=lambda item: (-item.confidence_bps, item.product_number))
    return ranked[:limit]
