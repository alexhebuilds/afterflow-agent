#!/usr/bin/env python3
"""Build browser-friendly catalog assets from the audited eufy snapshot."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "data/reference/eufy_service/full_catalog"
OUTPUT_DIR = ROOT / "frontend/public/catalog"
S1_PRO_ID = "a085g00000GjKGLAA3"
S1_IMAGE_PATH = ROOT / "frontend/public/product-images/eufy-s1-pro-t2080.jpg"
S1_IMAGE_SHA256 = "1a92f71a580ed90d71fc3a6673def1656a730e731f104e93b598271ecc2ebf47"
S1_IMAGE_PUBLIC_URL = "/product-images/eufy-s1-pro-t2080.jpg"
SHARDS = tuple(f"{value:02x}" for value in range(256))


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, value: Any, output_root: Path) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    path.write_bytes(payload)
    return {
        "path": path.relative_to(output_root).as_posix(),
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    lines = [re.sub(r"\s+", " ", line).strip() for line in value.splitlines()]
    return "\n".join(line for line in lines if line)


def summarize(value: str, limit: int = 220) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    return f"{compact[:limit].rstrip()}..."


def normalize_specs(value: Any) -> list[dict[str, str]]:
    if isinstance(value, dict):
        return [
            {"label": str(label), "value": str(spec_value)}
            for label, spec_value in value.items()
            if spec_value not in (None, "")
        ]
    if not isinstance(value, list):
        return []

    specs: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        label = item.get("label") or item.get("name") or item.get("key")
        spec_value = item.get("value")
        if label and spec_value not in (None, ""):
            specs.append({"label": str(label), "value": str(spec_value)})
    return specs


def resource_shard(resource_id: str) -> str:
    suffix = resource_id.rsplit("-", 1)[-1]
    return suffix[:2].lower() if re.fullmatch(r"[0-9a-fA-F]{2,}", suffix) else "00"


def build() -> None:
    if not S1_IMAGE_PATH.exists():
        raise FileNotFoundError(f"Missing pinned S1 Pro image: {S1_IMAGE_PATH}")
    image_sha256 = hashlib.sha256(S1_IMAGE_PATH.read_bytes()).hexdigest()
    if image_sha256 != S1_IMAGE_SHA256:
        raise ValueError(
            f"S1 Pro image SHA-256 mismatch: expected {S1_IMAGE_SHA256}, got {image_sha256}"
        )

    source_manifest = read_json(SOURCE_DIR / "manifest.json")
    source_products = read_json(SOURCE_DIR / "product_profiles.json")
    source_resources = read_json(SOURCE_DIR / "resources.json")

    article_summaries: dict[str, str] = {}
    body_shards: dict[str, dict[str, str]] = {shard: {} for shard in SHARDS}
    with (SOURCE_DIR / "articles.ndjson").open(encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            resource_id = record["resource_id"]
            body = clean_text(record.get("article", {}).get("content_text"))
            if not body:
                continue
            shard = resource_shard(resource_id)
            body_shards[shard][resource_id] = body
            article_summaries[resource_id] = summarize(body)

    products: list[dict[str, Any]] = []
    category_counts: Counter[str] = Counter()
    for product in source_products:
        support_ids = product.get("support_resource_ids") or {}
        resource_ids = [
            resource_id
            for resource_type in ("downloads", "articles", "videos")
            for resource_id in support_ids.get(resource_type, [])
        ]
        category = product["first_category"]
        source_image_url = (product.get("image_urls") or [""])[0]
        category_counts[category] += 1
        products.append(
            {
                "product_id": product["product_id"],
                "name": product["product_name"],
                "model": product["model_number"],
                "brand": product["brand"],
                "category": category,
                "subcategory": product.get("second_category"),
                "category_path": product["category_path"],
                "image_url": S1_IMAGE_PUBLIC_URL
                if product["product_id"] == S1_PRO_ID
                else source_image_url,
                "source_image_url": source_image_url,
                "image_urls": product.get("image_urls") or [],
                "source_url": product["detail_page_url"],
                "source_record_url": product["source_product_url"],
                "description": product.get("description"),
                "sn_instructions": product.get("sn_instructions"),
                "box_contents": product.get("box_contents"),
                "specs": normalize_specs(product.get("spec_parameters")),
                "accessory_product_ids": product.get("accessory_product_ids") or [],
                "warranty_rule_ids": product.get("warranty_rule_ids") or [],
                "resource_ids": resource_ids,
                "support_counts": product["support_counts"],
                "field_availability": product["field_availability"],
                "service_supported": product["product_id"] == S1_PRO_ID,
            }
        )

    resources: list[dict[str, Any]] = []
    resource_type_counts: Counter[str] = Counter()
    knowledge_type_counts: Counter[str] = Counter()
    for resource in source_resources:
        resource_id = resource["resource_id"]
        resource_type = resource["resource_type"]
        knowledge_type = resource["knowledge_type"]
        body_available = resource_id in article_summaries
        resource_type_counts[resource_type] += 1
        knowledge_type_counts[knowledge_type] += 1
        resources.append(
            {
                "resource_id": resource_id,
                "product_ids": resource["product_ids"],
                "resource_type": resource_type,
                "knowledge_type": knowledge_type,
                "knowledge_type_provenance": resource["knowledge_type_provenance"],
                "knowledge_type_evidence": resource["knowledge_type_evidence"],
                "title": resource["title"],
                "summary": article_summaries.get(resource_id, ""),
                "source_url": resource["source_url"],
                "video_url": resource.get("video_url"),
                "thumbnail_url": resource.get("thumbnail_url"),
                "language": resource.get("manual_language") or resource.get("language"),
                "updated_at": resource.get("last_published_at")
                or resource.get("created_at"),
                "view_count": resource.get("view_count"),
                "body_available": body_available,
                "body_shard": resource_shard(resource_id)
                if body_available
                else None,
            }
        )

    products.sort(key=lambda item: (not item["service_supported"], item["category"], item["name"]))
    resources.sort(key=lambda item: (item["resource_type"], item["title"], item["resource_id"]))

    staging_dir = OUTPUT_DIR.with_name(f"{OUTPUT_DIR.name}.tmp")
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True)

    files = [
        write_json(staging_dir / "products.json", products, staging_dir),
        write_json(staging_dir / "resources.json", resources, staging_dir),
    ]
    for shard in SHARDS:
        files.append(
            write_json(
                staging_dir / "article-bodies" / f"{shard}.json",
                body_shards[shard],
                staging_dir,
            )
        )

    manifest = {
        "schema_version": 1,
        "source": "service.eufy.com",
        "source_schema_version": source_manifest["schema_version"],
        "collected_at_utc": source_manifest["collected_at_utc"],
        "counts": {
            "products": len(products),
            "resources": len(resources),
            "article_bodies": sum(len(items) for items in body_shards.values()),
            "categories": len(category_counts),
            "resource_types": dict(sorted(resource_type_counts.items())),
            "knowledge_types": dict(sorted(knowledge_type_counts.items())),
        },
        "categories": [
            {"name": name, "count": count}
            for name, count in sorted(category_counts.items())
        ],
        "service_supported_product_ids": [S1_PRO_ID],
        "pinned_assets": [
            {
                "path": S1_IMAGE_PUBLIC_URL,
                "source_url": next(
                    product["source_image_url"]
                    for product in products
                    if product["product_id"] == S1_PRO_ID
                ),
                "bytes": S1_IMAGE_PATH.stat().st_size,
                "sha256": S1_IMAGE_SHA256,
            }
        ],
        "limitations": source_manifest["limitations"],
        "files": files,
    }
    write_json(staging_dir / "manifest.json", manifest, staging_dir)

    if OUTPUT_DIR.exists():
        shutil.rmtree(OUTPUT_DIR)
    staging_dir.rename(OUTPUT_DIR)

    print(
        "Built frontend catalog: "
        f"{len(products)} products, {len(resources)} resources, "
        f"{sum(len(items) for items in body_shards.values())} article bodies"
    )


if __name__ == "__main__":
    build()
