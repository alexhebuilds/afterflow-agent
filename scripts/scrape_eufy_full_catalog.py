#!/usr/bin/env python3
"""Crawl all public Eufy support product profiles and linked knowledge."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import re
import shutil
import sys
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, ClassVar
from xml.etree import ElementTree

from PIL import Image, UnidentifiedImageError
from scrape_eufy_service import (
    DEFAULT_SOURCE,
    flatten_catalog,
    load_bytes,
    page_props,
    parse_next_data,
    sha256_bytes,
)

DEFAULT_OUTPUT_DIR = Path("data/reference/eufy_service/full_catalog")
DEFAULT_PRODUCT_SITEMAP = (
    "https://service.eufy.com/server-sitemap-index-product.xml"
)
DEFAULT_ARTICLE_SITEMAP = (
    "https://service.eufy.com/server-sitemap-index-article.xml"
)
SCHEMA_VERSION = 2
ALLOWED_IMAGE_HOSTS = {"support.eufy.com"}
IMAGE_MEDIA_TYPES = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}
MAX_PRODUCT_IMAGE_BYTES = 32 * 1024 * 1024


class TextExtractor(HTMLParser):
    """Convert support article HTML to readable plain text."""

    BLOCK_TAGS: ClassVar[set[str]] = {
        "br",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "li",
        "ol",
        "p",
        "table",
        "tr",
        "ul",
    }

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(
        self, tag: str, _attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        value = html.unescape("".join(self.parts)).replace("\xa0", " ")
        lines = [re.sub(r"\s+", " ", line).strip() for line in value.splitlines()]
        return "\n".join(line for line in lines if line)


class RateLimiter:
    """Apply a process-wide minimum interval between remote requests."""

    def __init__(self, interval_seconds: float) -> None:
        self.interval_seconds = max(0.0, interval_seconds)
        self.lock = threading.Lock()
        self.next_allowed = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = self.next_allowed - now
            if delay > 0:
                time.sleep(delay)
            self.next_allowed = time.monotonic() + self.interval_seconds


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export every active Eufy support product, its support-resource index, "
            "and optionally linked article bodies."
        )
    )
    parser.add_argument("--catalog-source", default=DEFAULT_SOURCE)
    parser.add_argument("--product-sitemap", default=DEFAULT_PRODUCT_SITEMAP)
    parser.add_argument("--article-sitemap", default=DEFAULT_ARTICLE_SITEMAP)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--request-interval", type=float, default=0.2)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--max-products", type=int)
    parser.add_argument("--max-articles", type=int)
    parser.add_argument(
        "--include-article-content",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Fetch the body of every linked FAQ/article (default: disabled).",
    )
    parser.add_argument(
        "--include-product-images",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Download and verify official product images as catalog assets "
            "(default: enabled)."
        ),
    )
    parser.add_argument(
        "--article-scope",
        choices=("linked", "sitemap"),
        default="linked",
        help="Article bodies to crawl when enabled (default: linked to active products).",
    )
    parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Reuse valid per-item JSON files (default: enabled).",
    )
    parser.add_argument(
        "--retain-source-cache",
        action=argparse.BooleanOptionalAction,
        default=False,
        help=(
            "Keep per-product and per-article source caches after aggregation "
            "(default: disabled)."
        ),
    )
    parser.add_argument(
        "--postprocess-only",
        action="store_true",
        help=(
            "Rebuild classification, reports, article export and checksums from "
            "existing files without making network requests."
        ),
    )
    parser.add_argument(
        "--product-images-only",
        action="store_true",
        help=(
            "Refresh product image assets from the existing product profiles "
            "without crawling product or article pages."
        ),
    )
    return parser.parse_args()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def write_ndjson(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            file.write("\n")
    temporary.replace(path)


def write_csv(
    path: Path,
    fields: list[str],
    rows: Iterable[dict[str, Any]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def load_cached_json(path: Path, identity_key: str, identity: str) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (
        isinstance(value, dict)
        and value.get("schema_version") == SCHEMA_VERSION
        and value.get(identity_key) == identity
    ):
        return value
    return None


def parse_sitemap(content: bytes) -> list[dict[str, str | None]]:
    root = ElementTree.fromstring(content)
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    rows: list[dict[str, str | None]] = []
    for node in root.findall(".//s:url", namespace):
        location = node.findtext("s:loc", namespaces=namespace)
        if not location:
            continue
        rows.append(
            {
                "url": location,
                "last_modified": node.findtext("s:lastmod", namespaces=namespace),
            }
        )
    return rows


def normalize_categories(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [
        {
            "group_name": item.get("dataCategoryGroupName"),
            "category_name": item.get("dataCategoryName"),
            "category_label": item.get("dataCategoryLabel"),
        }
        for item in (raw or [])
    ]


def resource_id(kind: str, stable_value: str) -> str:
    digest = hashlib.sha256(stable_value.encode("utf-8")).hexdigest()[:20]
    return f"{kind}-{digest}"


def article_url(url_name: str) -> str:
    return (
        "https://service.eufy.com/article-description/"
        + urllib.parse.quote(url_name, safe="-")
    )


def normalize_download(raw: dict[str, Any]) -> dict[str, Any]:
    url = str(raw.get("downloadLink") or "")
    return {
        "resource_id": resource_id("download", url or str(raw.get("title") or "")),
        "resource_type": "download",
        "title": raw.get("title"),
        "source_url": url or None,
        "language": raw.get("language"),
        "manual_language": raw.get("manualLanguage"),
        "created_at": raw.get("createdDate"),
        "last_published_at": raw.get("LastPublishedDate"),
        "view_count": int(raw.get("viewCount") or 0),
    }


def normalize_faq(raw: dict[str, Any]) -> dict[str, Any]:
    url_name = str(raw.get("urlName") or "")
    url = article_url(url_name) if url_name else None
    stable = str(raw.get("id") or url_name or raw.get("title") or "")
    return {
        "resource_id": resource_id("article", stable),
        "resource_type": "article",
        "article_id": str(raw.get("id") or "") or None,
        "title": raw.get("title"),
        "url_name": url_name or None,
        "source_url": url,
        "view_count": int(raw.get("viewCount") or 0),
        "like_count": int(raw.get("likeCount") or 0),
        "last_published_at": raw.get("LastPublishedDate"),
        "data_categories": normalize_categories(raw.get("dataCategories")),
    }


def normalize_video(raw: dict[str, Any]) -> dict[str, Any]:
    url_name = str(raw.get("urlName") or "")
    stable = url_name or str(raw.get("videoLink") or raw.get("title") or "")
    return {
        "resource_id": resource_id("video", stable),
        "resource_type": "video",
        "title": raw.get("title"),
        "url_name": url_name or None,
        "source_url": article_url(url_name) if url_name else None,
        "video_url": raw.get("videoLink"),
        "thumbnail_url": raw.get("videoImage"),
        "record_type": raw.get("recordType"),
        "language": raw.get("language"),
        "manual_language": raw.get("manualLanguage"),
        "view_count": int(raw.get("viewCount") or 0),
        "like_count": int(raw.get("likeCount") or 0),
        "data_categories": normalize_categories(raw.get("dataCategories")),
    }


def normalize_detail_support(raw: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {
        "downloads": [normalize_download(item) for item in raw.get("downloads", [])],
        "articles": [normalize_faq(item) for item in raw.get("faqs", [])],
        "videos": [normalize_video(item) for item in raw.get("videos", [])],
        "notices": raw.get("notices", []),
        "parameters": raw.get("parameters", []),
    }


def title_knowledge_type(title: str) -> tuple[str, str] | None:
    normalized = title.casefold().replace("_", " ")
    rules = [
        (
            "quick_start",
            r"\bqsg\b|quick[\s-]*(?:start|guide|installation)|getting started guide",
        ),
        (
            "compliance",
            r"declaration|conformity|\bfcc\b|\bukca\b|compliance|certificate",
        ),
        (
            "manual",
            (
                r"\bmanual\b|user[\s-]*guide|userguide|benutzerhandbuch|"
                r"gebruikers(?:gids|handleiding)|käyttöopas|uživatelsk|"
                r"používateľsk|brugervejledning|användarhandledning|"
                r"przewodnik użytkownika|gu[ií]a del usuario|guia do usuário|"
                r"guida per l.utente|取扱説明書|دليل المستخدم"
            ),
        ),
        ("error_code", r"error[\s-]*code|voice alert|error e\d|\bcode e\d"),
        (
            "policy",
            r"warranty|return policy|privacy policy|terms of (?:use|service)",
        ),
        (
            "troubleshooting",
            (
                r"troubleshoot|doesn.t|does not|not working|failed|failure|"
                r"unable|issue|problem|stuck|blurry|won.t|cannot|can.t"
            ),
        ),
        (
            "app_guide",
            r"\bapp\b|connect to wi[\s-]*fi|connect (?:ios|android)|smart integration",
        ),
        (
            "maintenance",
            r"\bclean(?:ing)?\b|maintain|maintenance|replace|replacement",
        ),
        (
            "setup_guide",
            r"set[\s-]*up|install|installation|mount|pair(?:ing)?|getting started",
        ),
        ("box_contents", r"what.?s in the box|package contents"),
        ("product_info", r"product introduction|specification|before you buy"),
    ]
    for knowledge_type, pattern in rules:
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            return knowledge_type, pattern
    return None


def classify_resource(resource: dict[str, Any]) -> dict[str, Any]:
    item = dict(resource)
    resource_type = str(item.get("resource_type") or "")
    if resource_type == "video":
        provenance = (
            "source_metadata"
            if str(item.get("record_type") or "").casefold() == "video"
            else "inferred"
        )
        evidence = (
            "record_type=Video"
            if provenance == "source_metadata"
            else "resource_type=video"
        )
        item.update(
            {
                "knowledge_type": "video",
                "knowledge_type_provenance": provenance,
                "knowledge_type_evidence": evidence,
            }
        )
        return item

    category_names = [
        str(category.get("category_name") or "")
        for category in item.get("data_categories", [])
    ]
    category_rules = [
        ("error_code", ("beep_error_voice_prompt",)),
        (
            "policy",
            (
                "privacy_policy",
                "policy_related",
                "service_guideline",
                "orders_shipment",
                "subscription_cancellation",
            ),
        ),
        ("troubleshooting", ("troubleshooting", "device_issues")),
        ("maintenance", ("maintenance_accessaries", "maintenance_accessories")),
        (
            "app_guide",
            (
                "app_setup",
                "app_usage",
                "_connection",
                "third_party_apps",
                "smart_intergrations",
            ),
        ),
        (
            "setup_guide",
            ("hardware_installation", "_installation", "_setup", "get_started"),
        ),
        ("manual", ("manual_and_download",)),
        ("faq", ("external_faq", "internal_faq")),
        ("product_info", ("before_you_buy", "product_inquiries")),
    ]
    if resource_type == "article":
        for knowledge_type, markers in category_rules:
            matched = next(
                (name for name in category_names if any(m in name.casefold() for m in markers)),
                None,
            )
            if matched:
                item.update(
                    {
                        "knowledge_type": knowledge_type,
                        "knowledge_type_provenance": "source_metadata",
                        "knowledge_type_evidence": f"data_category={matched}",
                    }
                )
                return item

    title_match = title_knowledge_type(str(item.get("title") or ""))
    if title_match:
        knowledge_type, pattern = title_match
        item.update(
            {
                "knowledge_type": knowledge_type,
                "knowledge_type_provenance": "inferred",
                "knowledge_type_evidence": f"title_pattern={pattern}",
            }
        )
        return item

    fallback = "faq" if resource_type == "article" else "other_document"
    item.update(
        {
            "knowledge_type": fallback,
            "knowledge_type_provenance": "inferred",
            "knowledge_type_evidence": f"resource_type={resource_type}",
        }
    )
    return item


def fetch_with_metadata(
    url: str,
    timeout: float,
    limiter: RateLimiter,
) -> tuple[bytes, str, str | None]:
    limiter.wait()
    return load_bytes(url, timeout)


def normalize_product_image_url(raw_url: str) -> str:
    url = "".join(
        character
        for character in raw_url.strip()
        if unicodedata.category(character) != "Cf"
    )
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_IMAGE_HOSTS:
        raise ValueError(f"untrusted product image URL: {url}")
    return parsed._replace(fragment="").geturl()


def inspect_product_image(content: bytes) -> tuple[str, str, str, int, int]:
    if not content or len(content) > MAX_PRODUCT_IMAGE_BYTES:
        raise ValueError(f"invalid product image size: {len(content)} bytes")
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
            image_format = str(image.format or "").upper()
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("product image cannot be decoded") from exc
    if image_format not in IMAGE_MEDIA_TYPES:
        raise ValueError(f"unsupported product image format: {image_format}")
    if width <= 0 or height <= 0 or width * height > 64_000_000:
        raise ValueError(f"invalid product image dimensions: {width}x{height}")
    media_type, extension = IMAGE_MEDIA_TYPES[image_format]
    return image_format, media_type, extension, width, height


def product_image_requests(
    profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    for profile in profiles:
        for position, raw_url in enumerate(profile.get("image_urls") or [], start=1):
            requests.append(
                {
                    "product_id": str(profile["product_id"]),
                    "position": position,
                    "source_url": normalize_product_image_url(str(raw_url)),
                }
            )
    return requests


def product_image_stem(product_id: str, position: int) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "-", product_id).strip("-")[:80]
    if not safe_id:
        safe_id = hashlib.sha256(product_id.encode("utf-8")).hexdigest()[:20]
    identity = hashlib.sha256(product_id.encode("utf-8")).hexdigest()[:8]
    return f"{safe_id}-{identity}-{position:02d}"


def image_asset_metadata(
    request: dict[str, Any],
    path: Path,
    output_dir: Path,
    resolved_url: str,
    content_type: str | None,
) -> dict[str, Any]:
    content = path.read_bytes()
    _image_format, media_type, _extension, width, height = inspect_product_image(
        content
    )
    return {
        "product_id": str(request["product_id"]),
        "position": int(request["position"]),
        "source_url": str(request["source_url"]),
        "resolved_url": resolved_url,
        "source_content_type": content_type,
        "relative_path": path.relative_to(output_dir).as_posix(),
        "media_type": media_type,
        "bytes": len(content),
        "sha256": sha256_bytes(content),
        "width": width,
        "height": height,
    }


def fetch_product_image(
    request: dict[str, Any],
    output_dir: Path,
    timeout: float,
    limiter: RateLimiter,
    resume: bool,
) -> dict[str, Any]:
    product_id = str(request["product_id"])
    position = int(request["position"])
    source_url = normalize_product_image_url(str(request["source_url"]))
    request = {**request, "source_url": source_url}
    image_dir = output_dir / "product_images"
    image_dir.mkdir(parents=True, exist_ok=True)
    stem = product_image_stem(product_id, position)

    if resume:
        for _media_type, extension in IMAGE_MEDIA_TYPES.values():
            existing = image_dir / f"{stem}{extension}"
            if not existing.is_file():
                continue
            try:
                return image_asset_metadata(
                    request,
                    existing,
                    output_dir,
                    source_url,
                    None,
                )
            except (OSError, ValueError):
                existing.unlink(missing_ok=True)

    content, resolved_url, content_type = fetch_with_metadata(
        source_url,
        timeout,
        limiter,
    )
    resolved = urllib.parse.urlparse(resolved_url)
    if resolved.scheme != "https" or resolved.hostname not in ALLOWED_IMAGE_HOSTS:
        raise ValueError(f"untrusted resolved product image URL: {resolved_url}")
    _image_format, _media_type, extension, _width, _height = inspect_product_image(
        content
    )
    output_path = image_dir / f"{stem}{extension}"
    temporary = output_path.with_suffix(output_path.suffix + ".part")
    temporary.write_bytes(content)
    temporary.replace(output_path)
    for _other_media_type, other_extension in IMAGE_MEDIA_TYPES.values():
        if other_extension != extension:
            (image_dir / f"{stem}{other_extension}").unlink(missing_ok=True)
    return image_asset_metadata(
        request,
        output_path,
        output_dir,
        resolved_url,
        content_type,
    )


def attach_product_images(
    profiles: list[dict[str, Any]],
    image_assets: list[dict[str, Any]],
) -> None:
    assets_by_product: dict[str, list[dict[str, Any]]] = {}
    for asset in image_assets:
        assets_by_product.setdefault(str(asset["product_id"]), []).append(asset)
    for profile in profiles:
        assets = sorted(
            assets_by_product.get(str(profile["product_id"]), []),
            key=lambda item: int(item["position"]),
        )
        profile["images"] = assets
        if assets:
            availability = "published"
        elif profile.get("image_urls"):
            availability = "unavailable"
        else:
            availability = "not_published"
        profile.setdefault("field_availability", {})["images"] = availability


def product_image_assets(
    profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return sorted(
        (
            asset
            for profile in profiles
            for asset in profile.get("images") or []
        ),
        key=lambda item: (str(item["product_id"]), int(item["position"])),
    )


def fetch_product_detail(
    product: dict[str, Any],
    detail_dir: Path,
    timeout: float,
    limiter: RateLimiter,
    resume: bool,
) -> dict[str, Any]:
    product_id = str(product["product_id"])
    output_path = detail_dir / f"{product_id}.json"
    if resume:
        cached = load_cached_json(output_path, "product_id", product_id)
        if cached:
            return cached

    url = str(product["detail_page_url"])
    content, resolved_url, content_type = fetch_with_metadata(url, timeout, limiter)
    next_data = parse_next_data(content)
    props = page_props(next_data)
    wrapper = props.get("sfProductInfo")
    raw = wrapper.get("data") if isinstance(wrapper, dict) else None
    if not isinstance(raw, dict):
        raise TypeError("sfProductInfo.data is missing")
    detail_product = raw.get("product")
    if not isinstance(detail_product, dict) or detail_product.get("id") != product_id:
        raise ValueError(
            f"detail identity mismatch: expected {product_id}, "
            f"received {detail_product.get('id') if isinstance(detail_product, dict) else None!r}"
        )

    support = normalize_detail_support(raw)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "product_id": product_id,
        "fetched_at_utc": utc_now(),
        "source": {
            "requested_url": url,
            "resolved_url": resolved_url,
            "content_type": content_type,
            "source_sha256": sha256_bytes(content),
            "source_bytes": len(content),
            "next_build_id": next_data.get("buildId"),
        },
        "detail_product": detail_product,
        "breadcrumb_path": props.get("breadcrumbPath") or {},
        "support": support,
    }
    write_json(output_path, payload)
    return payload


def fetch_article_detail(
    item: dict[str, Any],
    article_dir: Path,
    timeout: float,
    limiter: RateLimiter,
    resume: bool,
) -> dict[str, Any]:
    item_id = str(item["resource_id"])
    output_path = article_dir / f"{item_id}.json"
    if resume:
        cached = load_cached_json(output_path, "resource_id", item_id)
        if cached:
            return cached

    url = str(item["source_url"])
    content, resolved_url, content_type = fetch_with_metadata(url, timeout, limiter)
    next_data = parse_next_data(content)
    props = page_props(next_data)
    wrapper = props.get("sfArticleInfo")
    raw = wrapper.get("data") if isinstance(wrapper, dict) else None
    if not isinstance(raw, dict) or not isinstance(raw.get("article"), dict):
        raise TypeError("sfArticleInfo.data.article is missing")
    article = raw["article"]
    content_html = str(article.get("content") or "")
    parser = TextExtractor()
    parser.feed(content_html)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "resource_id": item_id,
        "fetched_at_utc": utc_now(),
        "source": {
            "requested_url": url,
            "resolved_url": resolved_url,
            "content_type": content_type,
            "source_sha256": sha256_bytes(content),
            "source_bytes": len(content),
            "next_build_id": next_data.get("buildId"),
        },
        "article": {
            "article_id": str(article.get("id") or "") or None,
            "title": article.get("title"),
            "content_html": content_html,
            "content_text": parser.text(),
            "view_count": int(article.get("viewCount") or 0),
            "like_count": int(article.get("likeCount") or 0),
            "last_published_at": article.get("LastPublishedDate"),
            "video_url": article.get("videoLink") or None,
            "thumbnail_url": article.get("videoImage") or None,
            "download_url": article.get("downloadLink") or None,
        },
    }
    write_json(output_path, payload)
    return payload


def crawl_items(
    items: list[dict[str, Any]],
    key: Callable[[dict[str, Any]], str],
    worker: Callable[[dict[str, Any]], dict[str, Any]],
    workers: int,
    label: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    total = len(items)
    completed = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures: dict[Future[dict[str, Any]], dict[str, Any]] = {
            executor.submit(worker, item): item for item in items
        }
        for future in as_completed(futures):
            item = futures[future]
            completed += 1
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001 - each URL must be audited
                failures.append(
                    {
                        "kind": label,
                        "item_key": key(item),
                        "url": item.get("source_url") or item.get("detail_page_url"),
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                )
            if completed == total or completed % 20 == 0:
                print(
                    f"[{label}] {completed}/{total} "
                    f"ok={len(results)} failed={len(failures)}",
                    flush=True,
                )
    return results, failures


def merge_resources(
    products: list[dict[str, Any]],
    details: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[dict[str, Any]]]:
    details_by_id = {item["product_id"]: item for item in details}
    resources: dict[str, dict[str, Any]] = {}
    links: set[tuple[str, str, str]] = set()
    profiles: list[dict[str, Any]] = []

    for product in products:
        product_id = str(product["product_id"])
        detail = details_by_id.get(product_id)
        support = detail.get("support", {}) if detail else {}
        spec_parameters = (
            product.get("spec_parameters")
            or support.get("parameters")
            or None
        )
        resource_ids: dict[str, list[str]] = {
            "downloads": [],
            "articles": [],
            "videos": [],
        }
        for group, group_resource_ids in resource_ids.items():
            for resource in support.get(group, []):
                item = classify_resource(resource)
                item_id = str(item["resource_id"])
                existing = resources.setdefault(item_id, {**item, "product_ids": []})
                if product_id not in existing["product_ids"]:
                    existing["product_ids"].append(product_id)
                group_resource_ids.append(item_id)
                links.add((product_id, item_id, str(item["resource_type"])))

        profiles.append(
            {
                **product,
                "images": [],
                "spec_parameters": spec_parameters,
                "description": None,
                "sn_instructions": None,
                "box_contents": None,
                "accessory_product_ids": [],
                "warranty_rule_ids": [],
                "support_resource_ids": resource_ids,
                "support_counts": {
                    key: len(value)
                    for key, value in resource_ids.items()
                }
                | {
                    "notices": len(support.get("notices", [])),
                    "parameters": len(support.get("parameters", [])),
                },
                "detail_status": "success" if detail else "failed",
                "source_detail_sha256": (
                    detail.get("source", {}).get("source_sha256") if detail else None
                ),
                "field_availability": {
                    "basic_identity": "published",
                    "images": "not_published",
                    "specifications": (
                        "published" if spec_parameters else "not_published"
                    ),
                    "sn_instructions": "not_published",
                    "box_contents": "not_published",
                    "accessory_compatibility": "not_published",
                    "product_warranty_rules": "not_published",
                },
            }
        )

    resource_rows = sorted(resources.values(), key=lambda item: item["resource_id"])
    for item in resource_rows:
        item["product_ids"].sort()
    link_rows = [
        {
            "product_id": product_id,
            "resource_id": item_id,
            "resource_type": resource_type,
        }
        for product_id, item_id, resource_type in sorted(links)
    ]
    return resource_rows, link_rows, profiles


def article_resource_from_sitemap(row: dict[str, str | None]) -> dict[str, Any]:
    url = str(row["url"])
    slug = urllib.parse.unquote(url.rstrip("/").rsplit("/", maxsplit=1)[-1])
    return {
        "resource_id": resource_id("article-url", slug),
        "resource_type": "article",
        "title": None,
        "url_name": slug,
        "source_url": url,
        "sitemap_last_modified": row.get("last_modified"),
        "product_ids": [],
    }


def file_sha256(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_ndjson(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def load_article_cache(
    output_dir: Path,
    resources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    article_dir = output_dir / "article_details"
    rows: list[dict[str, Any]] = []
    for resource in resources:
        if resource.get("resource_type") != "article":
            continue
        path = article_dir / f"{resource['resource_id']}.json"
        if path.is_file():
            value = load_json(path)
            if isinstance(value, dict):
                rows.append(value)
    return sorted(rows, key=lambda item: str(item["resource_id"]))


def load_existing_articles(
    output_dir: Path,
    resources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    article_ids = {
        str(item["resource_id"])
        for item in resources
        if item.get("resource_type") == "article"
    }
    rows = load_article_cache(output_dir, resources)
    if len(rows) == len(article_ids):
        return rows
    article_export_path = output_dir / "articles.ndjson"
    if not article_export_path.is_file():
        return rows
    return sorted(
        (
            item
            for item in load_ndjson(article_export_path)
            if str(item.get("resource_id")) in article_ids
        ),
        key=lambda item: str(item["resource_id"]),
    )


def build_article_exports(
    resources: list[dict[str, Any]],
    article_details: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    resources_by_id = {str(item["resource_id"]): item for item in resources}
    rows: list[dict[str, Any]] = []
    for detail in article_details:
        item = resources_by_id.get(str(detail["resource_id"]), {})
        rows.append(
            {
                **detail,
                "knowledge_type": item.get("knowledge_type"),
                "knowledge_type_provenance": item.get(
                    "knowledge_type_provenance"
                ),
                "knowledge_type_evidence": item.get("knowledge_type_evidence"),
                "product_ids": item.get("product_ids", []),
                "data_categories": item.get("data_categories", []),
            }
        )
    return rows


def coverage_entry(present: int, total: int) -> dict[str, int | float]:
    return {
        "present": present,
        "missing": total - present,
        "coverage_percent": round(100 * present / total, 2) if total else 0.0,
    }


def build_coverage_report(
    profiles: list[dict[str, Any]],
    resources: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    article_details: list[dict[str, Any]],
) -> dict[str, Any]:
    total_products = len(profiles)
    field_checks: dict[str, Callable[[dict[str, Any]], bool]] = {
        "product_id": lambda item: bool(item.get("product_id")),
        "product_name": lambda item: bool(item.get("product_name")),
        "model_number": lambda item: bool(item.get("model_number")),
        "brand": lambda item: bool(item.get("brand")),
        "first_category": lambda item: bool(item.get("first_category")),
        "second_category": lambda item: bool(item.get("second_category")),
        "category_path": lambda item: bool(item.get("category_path")),
        "source_product_url": lambda item: bool(item.get("source_product_url")),
        "detail_page_url": lambda item: bool(item.get("detail_page_url")),
        "image_source_urls": lambda item: bool(item.get("image_urls")),
        "images": lambda item: bool(item.get("images")),
        "specifications": lambda item: bool(item.get("spec_parameters")),
        "description": lambda item: bool(item.get("description")),
        "sn_instructions": lambda item: bool(item.get("sn_instructions")),
        "box_contents": lambda item: bool(item.get("box_contents")),
        "accessory_compatibility": lambda item: bool(
            item.get("accessory_product_ids")
        ),
        "product_warranty_rules": lambda item: bool(item.get("warranty_rule_ids")),
        "downloads": lambda item: item.get("support_counts", {}).get("downloads", 0)
        > 0,
        "articles": lambda item: item.get("support_counts", {}).get("articles", 0)
        > 0,
        "videos": lambda item: item.get("support_counts", {}).get("videos", 0) > 0,
    }
    field_coverage = {
        field: coverage_entry(
            sum(bool(check(profile)) for profile in profiles),
            total_products,
        )
        for field, check in field_checks.items()
    }

    category_counts: dict[str, int] = {}
    for profile in profiles:
        name = str(profile.get("first_category") or "not_published")
        category_counts[name] = category_counts.get(name, 0) + 1

    knowledge_counts: dict[str, int] = {}
    provenance_counts: dict[str, int] = {}
    resource_type_counts: dict[str, int] = {}
    for resource in resources:
        knowledge_type = str(resource.get("knowledge_type") or "unclassified")
        provenance = str(
            resource.get("knowledge_type_provenance") or "unclassified"
        )
        resource_type = str(resource.get("resource_type") or "unknown")
        knowledge_counts[knowledge_type] = knowledge_counts.get(knowledge_type, 0) + 1
        provenance_counts[provenance] = provenance_counts.get(provenance, 0) + 1
        resource_type_counts[resource_type] = (
            resource_type_counts.get(resource_type, 0) + 1
        )

    empty_articles = [
        {
            "resource_id": item.get("resource_id"),
            "title": item.get("article", {}).get("title"),
            "source_url": item.get("source", {}).get("resolved_url"),
        }
        for item in article_details
        if not item.get("article", {}).get("content_text")
    ]
    nonempty_articles = len(article_details) - len(empty_articles)
    return {
        "schema_version": SCHEMA_VERSION,
        "product_count": total_products,
        "category_node_count": len(categories),
        "field_coverage": field_coverage,
        "top_level_category_counts": dict(sorted(category_counts.items())),
        "resource_count": len(resources),
        "resource_type_counts": dict(sorted(resource_type_counts.items())),
        "knowledge_type_counts": dict(sorted(knowledge_counts.items())),
        "knowledge_type_provenance_counts": dict(sorted(provenance_counts.items())),
        "article_content": {
            "fetched_pages": len(article_details),
            "nonempty_bodies": nonempty_articles,
            "empty_bodies": len(empty_articles),
            "empty_body_resources": empty_articles,
        },
        "interpretation": [
            (
                "source_metadata means the public site exposed a matching record type "
                "or data category; inferred means a documented title/resource rule "
                "was applied."
            ),
            (
                "Zero coverage for unpublished fields is intentional. The crawler "
                "does not fabricate descriptions, serial-number locations, box "
                "contents, accessory compatibility or warranty rules."
            ),
        ],
    }


def write_coverage_markdown(path: Path, report: dict[str, Any]) -> None:
    field_rows = "\n".join(
        (
            f"| `{name}` | {value['present']} | {value['missing']} | "
            f"{value['coverage_percent']:.2f}% |"
        )
        for name, value in report["field_coverage"].items()
    )
    knowledge_rows = "\n".join(
        f"| `{name}` | {count} |"
        for name, count in report["knowledge_type_counts"].items()
    )
    category_rows = "\n".join(
        f"| {name} | {count} |"
        for name, count in report["top_level_category_counts"].items()
    )
    article_content = report["article_content"]
    empty_article_rows = "\n".join(
        (
            f"- `{item['resource_id']}`：[{item['title']}]"
            f"({item['source_url']})"
        )
        for item in article_content["empty_body_resources"]
    )
    empty_article_section = (
        f"\n## 官网空正文记录\n\n{empty_article_rows}\n"
        if empty_article_rows
        else ""
    )
    content = f"""# Eufy Support 数据覆盖报告

## 摘要

- 有效产品：{report["product_count"]}
- 分类节点：{report["category_node_count"]}
- 去重资源：{report["resource_count"]}
- 已抓取文章页：{article_content["fetched_pages"]}
- 非空文章正文：{article_content["nonempty_bodies"]}
- 官网空正文：{article_content["empty_bodies"]}
{empty_article_section}

## 产品字段覆盖

| 字段 | 有值 | 缺失 | 覆盖率 |
| --- | ---: | ---: | ---: |
{field_rows}

## 知识类型

`source_metadata` 表示官网元数据直接提供对应分类依据；`inferred` 表示按标题或资源
类型规则推断。具体依据保存在每条资源的 `knowledge_type_evidence`。

| 知识类型 | 资源数 |
| --- | ---: |
{knowledge_rows}

## 一级品类

| 品类 | 产品数 |
| --- | ---: |
{category_rows}
"""
    path.write_text(content, encoding="utf-8")


def build_cache_inventory(
    output_dir: Path,
    profiles: list[dict[str, Any]],
    article_details: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    items = [
        ("product", str(profile["product_id"]))
        for profile in profiles
    ] + [
        ("article", str(detail["resource_id"]))
        for detail in article_details
    ]
    rows: list[dict[str, Any]] = []
    for cache_type, item_id in items:
        directory = "product_details" if cache_type == "product" else "article_details"
        path = output_dir / directory / f"{item_id}.json"
        value = load_json(path)
        source = value.get("source", {})
        rows.append(
            {
                "cache_type": cache_type,
                "item_id": item_id,
                "relative_path": path.relative_to(output_dir).as_posix(),
                "file_sha256": file_sha256(path),
                "source_url": source.get("resolved_url"),
                "source_sha256": source.get("source_sha256"),
                "source_bytes": source.get("source_bytes"),
                "schema_version": value.get("schema_version"),
            }
        )
    return rows


def write_readme(
    path: Path,
    manifest: dict[str, Any],
) -> None:
    counts = manifest["counts"]
    source_cache_retained = manifest["postprocessing"]["source_cache_retained"]
    source_cache_line = (
        "- `product_details/*.json`、`article_details/*.json`、"
        "`cache_inventory.ndjson`：可选逐页来源缓存与本地 SHA 清单。"
        if source_cache_retained
        else (
            "- 默认使用紧凑快照，不保留可由聚合数据或官网重新生成的逐页来源缓存；"
            "需要断点缓存时使用 `--retain-source-cache`。"
        )
    )
    content = f"""# Eufy Support 全量产品档案快照

> 来源：<https://service.eufy.com/>
> 采集时间：{manifest["collected_at_utc"]}
> Schema：v{SCHEMA_VERSION}

## 覆盖范围

- 首页目录有效产品：{counts["catalog_products"]}
- 产品 sitemap URL：{counts["sitemap_product_urls"]}
- sitemap 过期/孤儿产品 URL：{counts["stale_sitemap_product_urls"]}
- 成功抓取产品详情：{counts["successful_product_details"]}
- 产品详情失败：{counts["failed_product_details"]}
- 本地产品图片：{counts["product_images"]}
- 有本地图片的产品：{counts["products_with_images"]}
- 产品图片抓取失败：{counts["failed_product_images"]}
- 去重支持资源：{counts["unique_resources"]}
- 产品与资料关联：{counts["product_resource_links"]}
- 已抓取文章页：{counts["article_pages"]}
- 非空文章正文：{counts["article_bodies"]}
- 官网空正文：{counts["empty_article_bodies"]}
- 文章页面抓取失败：{counts["failed_article_pages"]}

## 文件

- `product_profiles.json`：面向 Product Profile 的产品主表。
- `product_images/`：已解码校验的官方产品原图。
- `product_images_manifest.json`：图片来源、路径、尺寸、字节数与 SHA-256 清单。
- `categories.json`：分类树扁平节点。
- `resources.json`：去重后的手册、FAQ/文章、视频索引及关联产品。
- `product_resource_links.csv`：产品与资料的多对多关系。
- `articles.ndjson`：含知识类型、关联产品、正文和逐文章来源校验。
- `coverage_report.json` / `coverage_report.md`：分类统计与字段覆盖率。
{source_cache_line}
- `sitemap_audit.json`：目录与 sitemap 差异，避免把空详情页算作有效产品。
- `failures.json`：逐 URL 失败审计。
- `manifest.json`、`SHA256SUMS`：采集参数、计数与产物 SHA-256。

## 字段边界

官网当前公开产品目录稳定提供产品 ID、名称、PN、分类和图片；产品详情提供下载、
FAQ、视频和少量参数。未公开的产品简介、SN 位置、包装盒清单、配件兼容关系及逐型号
质保规则均保留为 `null` / `not_published`，不从标题猜测。

`knowledge_type_provenance=source_metadata` 表示官网记录类型或数据分类提供直接依据；
`inferred` 表示按标题或资源类型规则推断，规则证据保存在
`knowledge_type_evidence`。

刷新索引：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py
```

继续抓取所有有效产品关联的文章正文：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --include-article-content
```

仅校验本地图片并重试缺失图片：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --product-images-only
```

仅使用现有聚合数据重建知识分类、覆盖报告和校验文件：

```bash
backend/.venv/bin/python scripts/scrape_eufy_full_catalog.py --postprocess-only
```

校验：

```bash
(cd {path.parent.as_posix()} && shasum -a 256 -c SHA256SUMS)
backend/.venv/bin/python scripts/validate_eufy_full_catalog.py
```
"""
    path.write_text(content, encoding="utf-8")


def finalize_outputs(
    output_dir: Path,
    manifest: dict[str, Any],
    profiles: list[dict[str, Any]],
    resources: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    article_details: list[dict[str, Any]],
    retain_source_cache: bool,
) -> None:
    attach_product_images(profiles, product_image_assets(profiles))
    enriched_resources = [classify_resource(item) for item in resources]
    image_assets = product_image_assets(profiles)
    write_json(output_dir / "product_profiles.json", profiles)
    write_json(
        output_dir / "product_images_manifest.json",
        {
            "schema_version": SCHEMA_VERSION,
            "asset_count": len(image_assets),
            "assets": image_assets,
        },
    )
    write_json(output_dir / "resources.json", enriched_resources)
    write_ndjson(
        output_dir / "articles.ndjson",
        build_article_exports(enriched_resources, article_details),
    )
    report = build_coverage_report(
        profiles,
        enriched_resources,
        categories,
        article_details,
    )
    write_json(output_dir / "coverage_report.json", report)
    write_coverage_markdown(output_dir / "coverage_report.md", report)
    cache_inventory_path = output_dir / "cache_inventory.ndjson"
    if retain_source_cache:
        write_ndjson(
            cache_inventory_path,
            build_cache_inventory(output_dir, profiles, article_details),
        )
    else:
        cache_inventory_path.unlink(missing_ok=True)
        (output_dir / "product_profiles.csv").unlink(missing_ok=True)
        shutil.rmtree(output_dir / "product_details", ignore_errors=True)
        shutil.rmtree(output_dir / "article_details", ignore_errors=True)

    article_content = report["article_content"]
    manifest["counts"].update(
        {
            "article_pages": article_content["fetched_pages"],
            "article_bodies": article_content["nonempty_bodies"],
            "empty_article_bodies": article_content["empty_bodies"],
            "failed_article_pages": manifest["counts"].pop(
                "failed_article_bodies", 0
            ),
            "product_images": len(image_assets),
            "products_with_images": sum(
                bool(profile.get("images")) for profile in profiles
            ),
            "failed_product_images": manifest["counts"].get(
                "failed_product_images", 0
            ),
            "knowledge_type_counts": report["knowledge_type_counts"],
        }
    )
    manifest["postprocessing"] = {
        "knowledge_taxonomy": "traceweave-eufy-v1",
        "knowledge_type_provenance_values": ["source_metadata", "inferred"],
        "source_cache_retained": retain_source_cache,
    }
    if retain_source_cache:
        manifest["postprocessing"]["cache_inventory_algorithm"] = "sha256"
    write_json(output_dir / "manifest.json", manifest)
    write_readme(output_dir / "README.md", manifest)

    checksum_paths = sorted(
        (
            path
            for path in output_dir.iterdir()
            if path.is_file() and path.name != "SHA256SUMS"
        ),
        key=lambda item: item.name,
    )
    (output_dir / "SHA256SUMS").write_text(
        "".join(f"{file_sha256(path)}  {path.name}\n" for path in checksum_paths),
        encoding="ascii",
    )


def postprocess_existing(output_dir: Path, retain_source_cache: bool) -> int:
    required = [
        "categories.json",
        "product_profiles.json",
        "resources.json",
        "manifest.json",
    ]
    missing = [name for name in required if not (output_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(
            "postprocess input is incomplete: " + ", ".join(missing)
        )
    categories = load_json(output_dir / "categories.json")
    profiles = load_json(output_dir / "product_profiles.json")
    resources = [
        classify_resource(item)
        for item in load_json(output_dir / "resources.json")
    ]
    manifest = load_json(output_dir / "manifest.json")
    article_details = load_existing_articles(output_dir, resources)
    finalize_outputs(
        output_dir,
        manifest,
        profiles,
        resources,
        categories,
        article_details,
        retain_source_cache,
    )
    print(json.dumps(manifest["counts"], ensure_ascii=False, indent=2))
    print(f"postprocessed without network access: {output_dir}")
    return 0


def refresh_product_images(
    output_dir: Path,
    workers: int,
    request_interval: float,
    timeout: float,
    resume: bool,
) -> int:
    required = [
        "categories.json",
        "product_profiles.json",
        "resources.json",
        "manifest.json",
    ]
    missing = [name for name in required if not (output_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(
            "product image refresh input is incomplete: " + ", ".join(missing)
        )
    profiles = load_json(output_dir / "product_profiles.json")
    resources = load_json(output_dir / "resources.json")
    categories = load_json(output_dir / "categories.json")
    manifest = load_json(output_dir / "manifest.json")
    article_details = load_existing_articles(output_dir, resources)
    limiter = RateLimiter(request_interval)
    requests = product_image_requests(profiles)
    image_worker = lambda item: fetch_product_image(
        item,
        output_dir,
        timeout,
        limiter,
        resume,
    )
    image_assets, image_failures = crawl_items(
        requests,
        lambda item: f"{item['product_id']}:{item['position']}",
        image_worker,
        workers,
        "product_image",
    )
    attach_product_images(profiles, image_assets)
    previous_failures = load_json(output_dir / "failures.json")
    failures = [
        item
        for item in previous_failures
        if item.get("kind") != "product_image"
    ] + image_failures
    write_json(output_dir / "failures.json", failures)
    manifest.setdefault("crawl_config", {})["include_product_images"] = True
    manifest["counts"].update(
        {
            "requested_product_images": len(requests),
            "product_images": len(image_assets),
            "products_with_images": sum(
                bool(profile.get("images")) for profile in profiles
            ),
            "failed_product_images": len(image_failures),
        }
    )
    retain_source_cache = bool(
        manifest.get("postprocessing", {}).get("source_cache_retained")
    )
    finalize_outputs(
        output_dir,
        manifest,
        profiles,
        resources,
        categories,
        article_details,
        retain_source_cache,
    )
    print(json.dumps(manifest["counts"], ensure_ascii=False, indent=2))
    print(f"product images refreshed: {output_dir}")
    return 1 if image_failures else 0


def main() -> int:
    args = parse_args()
    if not 1 <= args.workers <= 12:
        raise ValueError("--workers must be between 1 and 12")
    output_dir: Path = args.output_dir
    if args.postprocess_only:
        return postprocess_existing(output_dir, args.retain_source_cache)
    if args.product_images_only:
        return refresh_product_images(
            output_dir,
            args.workers,
            args.request_interval,
            args.timeout,
            args.resume,
        )
    detail_dir = output_dir / "product_details"
    article_dir = output_dir / "article_details"
    output_dir.mkdir(parents=True, exist_ok=True)
    detail_dir.mkdir(parents=True, exist_ok=True)
    limiter = RateLimiter(args.request_interval)
    failures: list[dict[str, Any]] = []
    collected_at = utc_now()

    catalog_bytes, catalog_resolved, catalog_type = load_bytes(
        args.catalog_source, args.timeout
    )
    catalog_next_data = parse_next_data(catalog_bytes)
    catalog_props = page_props(catalog_next_data)
    categories = catalog_props.get("sfProductCategories")
    if not isinstance(categories, dict):
        raise TypeError("sfProductCategories is missing from the catalog page")
    category_rows, products = flatten_catalog(categories)
    products.sort(key=lambda item: str(item["product_id"]))

    sitemap_bytes, sitemap_resolved, sitemap_type = load_bytes(
        args.product_sitemap, args.timeout
    )
    sitemap_rows = parse_sitemap(sitemap_bytes)
    sitemap_ids = {
        str(row["url"]).rstrip("/").rsplit("/", maxsplit=1)[-1]
        for row in sitemap_rows
    }
    catalog_ids = {str(product["product_id"]) for product in products}
    stale_ids = sorted(sitemap_ids - catalog_ids)
    missing_from_sitemap = sorted(catalog_ids - sitemap_ids)
    sitemap_audit = {
        "schema_version": SCHEMA_VERSION,
        "catalog_product_ids": sorted(catalog_ids),
        "sitemap_product_urls": sitemap_rows,
        "stale_sitemap_product_ids": stale_ids,
        "catalog_ids_missing_from_sitemap": missing_from_sitemap,
        "interpretation": (
            "Catalog entries are treated as active. Sitemap-only product URLs are "
            "retained for audit because sampled pages return an empty product object."
        ),
    }
    write_json(output_dir / "sitemap_audit.json", sitemap_audit)

    crawl_products = products[: args.max_products] if args.max_products else products
    product_worker = lambda item: fetch_product_detail(
        item,
        detail_dir,
        args.timeout,
        limiter,
        args.resume,
    )
    details, product_failures = crawl_items(
        crawl_products,
        lambda item: str(item["product_id"]),
        product_worker,
        args.workers,
        "product",
    )
    failures.extend(product_failures)
    details.sort(key=lambda item: item["product_id"])

    resources, links, profiles = merge_resources(crawl_products, details)
    profiles.sort(key=lambda item: str(item["product_id"]))
    image_requests = product_image_requests(profiles)
    image_assets: list[dict[str, Any]] = []
    image_failures: list[dict[str, Any]] = []
    if args.include_product_images:
        image_worker = lambda item: fetch_product_image(
            item,
            output_dir,
            args.timeout,
            limiter,
            args.resume,
        )
        image_assets, image_failures = crawl_items(
            image_requests,
            lambda item: f"{item['product_id']}:{item['position']}",
            image_worker,
            args.workers,
            "product_image",
        )
        failures.extend(image_failures)
    else:
        shutil.rmtree(output_dir / "product_images", ignore_errors=True)
    attach_product_images(profiles, image_assets)
    write_json(output_dir / "categories.json", category_rows)
    write_json(output_dir / "product_profiles.json", profiles)
    write_json(output_dir / "resources.json", resources)
    write_csv(
        output_dir / "product_resource_links.csv",
        ["product_id", "resource_id", "resource_type"],
        links,
    )

    article_details: list[dict[str, Any]] = []
    article_failures: list[dict[str, Any]] = []
    article_sitemap_metadata: dict[str, Any] | None = None
    if args.include_article_content:
        article_items = [
            item
            for item in resources
            if item["resource_type"] == "article" and item.get("source_url")
        ]
        if args.article_scope == "sitemap":
            article_sitemap_bytes, article_sitemap_resolved, article_sitemap_type = (
                load_bytes(args.article_sitemap, args.timeout)
            )
            article_sitemap_rows = parse_sitemap(article_sitemap_bytes)
            article_items_by_url = {
                str(item["source_url"]): item for item in article_items
            }
            for row in article_sitemap_rows:
                url = str(row["url"])
                article_items_by_url.setdefault(
                    url, article_resource_from_sitemap(row)
                )
            article_items = list(article_items_by_url.values())
            article_sitemap_metadata = {
                "requested_url": args.article_sitemap,
                "resolved_url": article_sitemap_resolved,
                "content_type": article_sitemap_type,
                "source_sha256": sha256_bytes(article_sitemap_bytes),
                "url_count": len(article_sitemap_rows),
            }
        article_items.sort(key=lambda item: str(item["resource_id"]))
        if args.max_articles:
            article_items = article_items[: args.max_articles]
        article_dir.mkdir(parents=True, exist_ok=True)
        article_worker = lambda item: fetch_article_detail(
            item,
            article_dir,
            args.timeout,
            limiter,
            args.resume,
        )
        article_details, article_failures = crawl_items(
            article_items,
            lambda item: str(item["resource_id"]),
            article_worker,
            args.workers,
            "article",
        )
        failures.extend(article_failures)
        article_details.sort(key=lambda item: item["resource_id"])
    else:
        article_details = load_existing_articles(output_dir, resources)

    write_json(output_dir / "failures.json", failures)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "collected_at_utc": collected_at,
        "crawl_config": {
            "workers": args.workers,
            "request_interval_seconds": args.request_interval,
            "resume": args.resume,
            "retain_source_cache": args.retain_source_cache,
            "max_products": args.max_products,
            "include_product_images": args.include_product_images,
            "include_article_content": args.include_article_content,
            "article_scope": args.article_scope,
            "max_articles": args.max_articles,
        },
        "sources": {
            "catalog": {
                "requested_url": args.catalog_source,
                "resolved_url": catalog_resolved,
                "content_type": catalog_type,
                "source_sha256": sha256_bytes(catalog_bytes),
                "next_build_id": catalog_next_data.get("buildId"),
            },
            "product_sitemap": {
                "requested_url": args.product_sitemap,
                "resolved_url": sitemap_resolved,
                "content_type": sitemap_type,
                "source_sha256": sha256_bytes(sitemap_bytes),
            },
            "article_sitemap": article_sitemap_metadata,
        },
        "counts": {
            "top_level_categories": len(categories),
            "category_nodes": len(category_rows),
            "catalog_products": len(products),
            "requested_product_details": len(crawl_products),
            "successful_product_details": len(details),
            "failed_product_details": len(product_failures),
            "requested_product_images": len(image_requests),
            "product_images": len(image_assets),
            "products_with_images": sum(
                bool(profile.get("images")) for profile in profiles
            ),
            "failed_product_images": len(image_failures),
            "sitemap_product_urls": len(sitemap_rows),
            "stale_sitemap_product_urls": len(stale_ids),
            "catalog_ids_missing_from_sitemap": len(missing_from_sitemap),
            "unique_resources": len(resources),
            "downloads": sum(
                item["resource_type"] == "download" for item in resources
            ),
            "articles": sum(
                item["resource_type"] == "article" for item in resources
            ),
            "videos": sum(item["resource_type"] == "video" for item in resources),
            "product_resource_links": len(links),
            "article_pages": len(article_details),
            "article_bodies": sum(
                bool(item.get("article", {}).get("content_text"))
                for item in article_details
            ),
            "empty_article_bodies": sum(
                not item.get("article", {}).get("content_text")
                for item in article_details
            ),
            "failed_article_bodies": len(article_failures),
        },
        "limitations": [
            (
                "Product descriptions, serial-number instructions, box contents, "
                "accessory compatibility and per-model warranty rules are not exposed "
                "by the current public product payload."
            ),
            (
                "Official product images are stored and checksummed. PDF and video "
                "binaries remain referenced by official URLs and are not downloaded."
            ),
            (
                "Sitemap-only product URLs are audited but excluded from active "
                "profiles when the catalog no longer lists them."
            ),
        ],
    }
    finalize_outputs(
        output_dir,
        manifest,
        profiles,
        resources,
        category_rows,
        article_details,
        args.retain_source_cache,
    )

    print(json.dumps(manifest["counts"], ensure_ascii=False, indent=2))
    print(f"output: {output_dir}")
    return 1 if product_failures or image_failures else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, TypeError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
