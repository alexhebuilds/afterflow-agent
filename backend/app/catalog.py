"""Read-only access to the aggregated public product catalog."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import urllib.parse
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings

ROOT = Path(__file__).resolve().parents[2]
IMAGE_MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp"}
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class CatalogUnavailable(RuntimeError):
    pass


class ProductImageUnavailable(RuntimeError):
    pass


def _resolved(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


@lru_cache(maxsize=8)
def _load_rows(path_value: str, modified_ns: int) -> tuple[dict[str, Any], ...]:
    del modified_ns
    value = json.loads(Path(path_value).read_text(encoding="utf-8"))
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise CatalogUnavailable(f"产品目录格式无效：{path_value}")
    return tuple(value)


def _rows(path: Path) -> tuple[dict[str, Any], ...]:
    try:
        return _load_rows(str(path), path.stat().st_mtime_ns)
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogUnavailable(f"无法读取产品目录：{path.name}") from exc


def product_profiles() -> tuple[dict[str, Any], ...]:
    return _rows(_resolved(get_settings().product_catalog_path))


def product_resources() -> dict[str, dict[str, Any]]:
    return {
        str(item["resource_id"]): item
        for item in _rows(_resolved(get_settings().product_resource_path))
        if item.get("resource_id")
    }


def find_product(identifier: str) -> dict[str, Any] | None:
    key = unicodedata.normalize("NFKC", identifier).strip().casefold()
    if not key:
        return None
    for product in product_profiles():
        if key in {
            str(product.get("product_id") or "").casefold(),
            str(product.get("model_number") or "").casefold(),
        }:
            return product
    return None


def controlled_product_context(product: dict[str, Any]) -> dict[str, Any]:
    product_id = str(product["product_id"])
    profile_payload = json.dumps(
        product,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    profile_version = hashlib.sha256(profile_payload).hexdigest()
    return {
        "product_id": product_id,
        "pn": str(product.get("model_number") or "").strip().upper() or None,
        "product_name": str(product.get("product_name") or product_id),
        "category_path": [str(item) for item in (product.get("category_path") or []) if item][:8],
        "profile_version": profile_version,
        "source_page_ref": product.get("source_product_url") or product.get("detail_page_url"),
        "evidence_ref": f"catalog:{product_id}:{profile_version[:16]}",
        "binding_kind": "controlled_catalog",
    }


def product_dto(product: dict[str, Any], include_resources: bool = False) -> dict[str, Any]:
    product_id = str(product["product_id"])
    try:
        _product_image_asset(product)
        image_url = f"/api/v1/products/{urllib.parse.quote(product_id, safe='')}/image"
    except ProductImageUnavailable:
        image_url = None
    dto = {
        "product_id": product_id,
        "product_name": product.get("product_name"),
        "model_number": product.get("model_number"),
        "brand": product.get("brand"),
        "first_category": product.get("first_category"),
        "second_category": product.get("second_category"),
        "category_path": product.get("category_path") or [],
        "description": product.get("description"),
        "support_counts": product.get("support_counts") or {},
        "field_availability": product.get("field_availability") or {},
        "source_product_url": product.get("source_product_url"),
        "detail_page_url": product.get("detail_page_url"),
        "image_url": image_url,
    }
    if include_resources:
        by_id = product_resources()
        resource_ids = product.get("support_resource_ids") or {}
        ordered_ids = [
            *resource_ids.get("downloads", []),
            *resource_ids.get("articles", []),
            *resource_ids.get("videos", []),
        ]
        dto["resources"] = [
            resource_dto(by_id[item_id]) for item_id in ordered_ids if item_id in by_id
        ]
    return dto


def resource_dto(resource: dict[str, Any]) -> dict[str, Any]:
    resource_type = str(resource.get("resource_type") or "article")
    source_url = _optional_text(resource.get("source_url"))
    download_url = _optional_text(resource.get("download_url"))
    video_url = _optional_text(resource.get("video_url"))
    if resource_type == "download":
        primary_url = download_url or source_url
    elif resource_type == "video":
        primary_url = source_url or video_url
    else:
        primary_url = source_url
    return {
        "id": resource.get("resource_id"),
        "title": resource.get("title") or "未命名官方资料",
        "url": primary_url,
        "kind": "manual" if resource_type == "download" else resource_type,
        "source_url": source_url,
        "download_url": download_url,
        "video_url": video_url,
        "thumbnail_url": _optional_text(resource.get("thumbnail_url")),
        "language": resource.get("manual_language") or resource.get("language") or "",
        "product_ids": [
            str(product_id)
            for product_id in (resource.get("product_ids") or [])
            if product_id
        ],
        "official": True,
        "indexed": False,
        "sha256": "",
        "product_numbers": [],
        "visibility": "public",
    }


def _optional_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def resource_metadata(
    resource_id: str | None = None,
    url: str | None = None,
) -> dict[str, Any] | None:
    resources = product_resources()
    if resource_id and resource_id in resources:
        return resource_dto(resources[resource_id])
    normalized_url = str(url or "").split("#", 1)[0].strip()
    if not normalized_url:
        return None
    for resource in resources.values():
        if normalized_url in {
            str(resource.get(field) or "").strip()
            for field in ("source_url", "download_url", "video_url")
        }:
            return resource_dto(resource)
    return None


def enrich_resource_reference(
    reference: dict[str, Any],
    resource_id: str | None = None,
) -> dict[str, Any]:
    metadata = resource_metadata(
        resource_id or reference.get("source_record_id"),
        reference.get("url"),
    )
    if metadata:
        return {
            **reference,
            "resource_id": metadata["id"],
            "url": metadata["url"] or reference.get("url"),
            "kind": metadata["kind"],
            "source_url": metadata["source_url"],
            "download_url": metadata["download_url"],
            "video_url": metadata["video_url"],
            "thumbnail_url": metadata["thumbnail_url"],
            "language": metadata["language"] or reference.get("language", ""),
            "product_ids": metadata["product_ids"] or reference.get("product_ids", []),
            "official": True,
        }
    raw_url = _optional_text(reference.get("url"))
    base_url = raw_url.split("#", 1)[0] if raw_url else None
    parsed = urllib.parse.urlparse(base_url or "")
    official = (
        reference.get("source_layer") == "official"
        or parsed.hostname == "service.eufy.com"
        or bool(parsed.hostname and parsed.hostname.endswith(".eufy.com"))
        or parsed.hostname == "salesforce-knowledge-download.s3.us-west-2.amazonaws.com"
    )
    download_url = None
    if reference.get("kind") == "manual" and base_url:
        if parsed.path.casefold().endswith(".pdf") or "knowledge-download" in (
            parsed.hostname or ""
        ):
            download_url = base_url
    return {
        **reference,
        "source_url": reference.get("source_url") or base_url,
        "download_url": reference.get("download_url") or download_url,
        "video_url": reference.get("video_url"),
        "thumbnail_url": reference.get("thumbnail_url"),
        "official": bool(reference.get("official") or official),
    }


def search_catalog_resources(
    query: str,
    kind: str = "",
    limit: int = 200,
) -> list[dict[str, Any]]:
    normalized_query = unicodedata.normalize("NFKC", query).strip().casefold()
    normalized_kind = unicodedata.normalize("NFKC", kind).strip().casefold()
    linked_resource_ids: set[str] = set()
    if normalized_query:
        for product in product_profiles():
            categories = product.get("category_path") or []
            product_text = " ".join(
                str(value or "")
                for value in (
                    product.get("product_name"),
                    product.get("model_number"),
                    product.get("brand"),
                    *categories,
                )
            ).casefold()
            if normalized_query not in product_text:
                continue
            resource_ids = product.get("support_resource_ids") or {}
            linked_resource_ids.update(
                str(resource_id)
                for resource_type in ("downloads", "articles", "videos")
                for resource_id in resource_ids.get(resource_type, [])
            )

    ranked = []
    for resource_id, resource in product_resources().items():
        dto = resource_dto(resource)
        if normalized_kind and dto["kind"].casefold() != normalized_kind:
            continue
        title_match = normalized_query in str(dto["title"]).casefold()
        if normalized_query and not title_match and resource_id not in linked_resource_ids:
            continue
        view_count = resource.get("view_count")
        ranked.append(
            (
                0 if title_match else 1,
                -(view_count if isinstance(view_count, int) else 0),
                str(dto["title"]).casefold(),
                dto,
            )
        )
    ranked.sort(key=lambda item: item[:3])
    return [item[3] for item in ranked[:limit]]


def search_products(query: str, category: str, offset: int, limit: int) -> dict[str, Any]:
    normalized_query = unicodedata.normalize("NFKC", query).strip().casefold()
    normalized_category = unicodedata.normalize("NFKC", category).strip().casefold()
    matches = []
    for product in product_profiles():
        categories = product.get("category_path") or []
        haystack = " ".join(
            str(value or "")
            for value in (
                product.get("product_name"),
                product.get("model_number"),
                product.get("brand"),
                *categories,
            )
        ).casefold()
        if normalized_query and normalized_query not in haystack:
            continue
        if normalized_category and normalized_category not in {
            str(item).casefold() for item in categories
        }:
            continue
        matches.append(product)
    matches.sort(
        key=lambda item: (
            str(item.get("first_category") or ""),
            str(item.get("product_name") or ""),
            str(item.get("model_number") or ""),
        )
    )
    return {
        "products": [product_dto(product) for product in matches[offset : offset + limit]],
        "total": len(matches),
        "offset": offset,
        "limit": limit,
    }


def _product_image_asset(product: dict[str, Any]) -> tuple[Path, str, str]:
    root = _resolved(get_settings().product_asset_root).resolve()
    image_root = (root / "product_images").resolve()
    for asset in product.get("images") or []:
        if not isinstance(asset, dict):
            continue
        relative_path = str(asset.get("relative_path") or "")
        media_type = str(asset.get("media_type") or "")
        expected_sha = str(asset.get("sha256") or "")
        expected_bytes = asset.get("bytes")
        if (
            not relative_path
            or media_type not in IMAGE_MEDIA_TYPES
            or not SHA256_PATTERN.fullmatch(expected_sha)
            or not isinstance(expected_bytes, int)
        ):
            continue
        path = (root / relative_path).resolve()
        try:
            path.relative_to(image_root)
        except ValueError:
            continue
        try:
            if path.is_file() and path.stat().st_size == expected_bytes:
                return path, media_type, expected_sha
        except OSError:
            continue
    raise ProductImageUnavailable("该产品没有已入库的本地图片")


@lru_cache(maxsize=512)
def _verified_sha256(path_value: str, modified_ns: int, expected_sha: str) -> bool:
    del modified_ns
    digest = hashlib.sha256()
    with Path(path_value).open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest() == expected_sha


def product_image(product: dict[str, Any]) -> tuple[Path, str]:
    images = product_images(product)
    if not images:
        raise ProductImageUnavailable("该产品没有已入库的本地图片")
    path, media_type, _ = images[0]
    return path, media_type


def product_images(product: dict[str, Any]) -> tuple[tuple[Path, str, str], ...]:
    """Return every verified local catalog image for one product."""

    root = _resolved(get_settings().product_asset_root).resolve()
    image_root = (root / "product_images").resolve()
    verified_images = []
    for asset in product.get("images") or []:
        if not isinstance(asset, dict):
            continue
        relative_path = str(asset.get("relative_path") or "")
        media_type = str(asset.get("media_type") or "")
        expected_sha = str(asset.get("sha256") or "")
        expected_bytes = asset.get("bytes")
        if (
            not relative_path
            or media_type not in IMAGE_MEDIA_TYPES
            or not SHA256_PATTERN.fullmatch(expected_sha)
            or not isinstance(expected_bytes, int)
        ):
            continue
        path = (root / relative_path).resolve()
        try:
            path.relative_to(image_root)
            stat = path.stat()
        except (OSError, ValueError):
            continue
        if not path.is_file() or stat.st_size != expected_bytes:
            continue
        if not _verified_sha256(str(path), stat.st_mtime_ns, expected_sha):
            continue
        verified_images.append((path, media_type, expected_sha))
    return tuple(verified_images)
