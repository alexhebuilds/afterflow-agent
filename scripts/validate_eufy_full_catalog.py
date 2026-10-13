#!/usr/bin/env python3
"""Validate an exported Eufy support catalog without network access."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

DEFAULT_ROOT = Path("data/reference/eufy_service/full_catalog")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
IMAGE_MEDIA_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    return parser.parse_args()


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_ndjson(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def duplicate_values(values: list[str]) -> set[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return duplicates


def validate_checksums(root: Path, errors: list[str]) -> int:
    checksum_path = root / "SHA256SUMS"
    checked = 0
    for line_number, line in enumerate(
        checksum_path.read_text(encoding="ascii").splitlines(),
        start=1,
    ):
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            errors.append(f"SHA256SUMS:{line_number}: invalid format")
            continue
        expected, relative_path = match.groups()
        path = root / relative_path
        if not path.is_file():
            errors.append(f"checksum target is missing: {relative_path}")
            continue
        actual = file_sha256(path)
        if actual != expected:
            errors.append(
                f"checksum mismatch: {relative_path}: {actual} != {expected}"
            )
        checked += 1
    return checked


def validate_cache_inventory(
    root: Path,
    inventory: list[dict[str, Any]],
    errors: list[str],
) -> None:
    relative_paths = [str(item.get("relative_path") or "") for item in inventory]
    duplicates = duplicate_values(relative_paths)
    if duplicates:
        errors.append(f"duplicate cache inventory paths: {sorted(duplicates)[:5]}")

    for item in inventory:
        relative_path = str(item.get("relative_path") or "")
        path = root / relative_path
        if not path.is_file():
            errors.append(f"cache file is missing: {relative_path}")
            continue
        expected = str(item.get("file_sha256") or "")
        actual = file_sha256(path)
        if actual != expected:
            errors.append(
                f"cache checksum mismatch: {relative_path}: {actual} != {expected}"
            )
        source_sha = str(item.get("source_sha256") or "")
        if not SHA256_PATTERN.fullmatch(source_sha):
            errors.append(f"invalid source SHA-256: {relative_path}")


def validate_product_images(
    root: Path,
    profiles: list[dict[str, Any]],
    image_manifest: dict[str, Any],
    errors: list[str],
) -> list[dict[str, Any]]:
    profile_assets = [
        asset
        for profile in profiles
        for asset in profile.get("images") or []
    ]
    manifest_assets = image_manifest.get("assets")
    if not isinstance(manifest_assets, list):
        errors.append("product image manifest assets is not a list")
        return []
    if image_manifest.get("asset_count") != len(manifest_assets):
        errors.append("product image manifest asset_count differs from assets")
    if profile_assets != manifest_assets:
        errors.append("product profile images differ from product image manifest")

    product_ids = {str(profile["product_id"]) for profile in profiles}
    relative_paths = [
        str(asset.get("relative_path") or "") for asset in manifest_assets
    ]
    duplicates = duplicate_values(relative_paths)
    if duplicates:
        errors.append(f"duplicate product image paths: {sorted(duplicates)[:5]}")

    root_resolved = root.resolve()
    for asset in manifest_assets:
        product_id = str(asset.get("product_id") or "")
        relative_path = str(asset.get("relative_path") or "")
        if product_id not in product_ids:
            errors.append(f"product image references unknown product: {product_id}")
        path = (root / relative_path).resolve()
        try:
            path.relative_to(root_resolved / "product_images")
        except ValueError:
            errors.append(f"product image path escapes asset directory: {relative_path}")
            continue
        if not path.is_file():
            errors.append(f"product image is missing: {relative_path}")
            continue
        expected_sha = str(asset.get("sha256") or "")
        if not SHA256_PATTERN.fullmatch(expected_sha):
            errors.append(f"invalid product image SHA-256: {relative_path}")
        elif file_sha256(path) != expected_sha:
            errors.append(f"product image checksum mismatch: {relative_path}")
        if path.stat().st_size != asset.get("bytes"):
            errors.append(f"product image byte count mismatch: {relative_path}")
        try:
            with Image.open(path) as image:
                image.verify()
                image_format = str(image.format or "").upper()
            with Image.open(path) as image:
                dimensions = image.size
        except (UnidentifiedImageError, OSError):
            errors.append(f"product image cannot be decoded: {relative_path}")
            continue
        if IMAGE_MEDIA_TYPES.get(image_format) != asset.get("media_type"):
            errors.append(f"product image media type mismatch: {relative_path}")
        if list(dimensions) != [asset.get("width"), asset.get("height")]:
            errors.append(f"product image dimensions mismatch: {relative_path}")
    return manifest_assets


def validate(root: Path) -> dict[str, int]:
    required = [
        "SHA256SUMS",
        "articles.ndjson",
        "categories.json",
        "coverage_report.json",
        "failures.json",
        "manifest.json",
        "product_images_manifest.json",
        "product_profiles.json",
        "product_resource_links.csv",
        "resources.json",
        "sitemap_audit.json",
    ]
    missing = [name for name in required if not (root / name).is_file()]
    if missing:
        raise FileNotFoundError("required files are missing: " + ", ".join(missing))

    errors: list[str] = []
    manifest = load_json(root / "manifest.json")
    counts = manifest["counts"]
    categories = load_json(root / "categories.json")
    profiles = load_json(root / "product_profiles.json")
    image_manifest = load_json(root / "product_images_manifest.json")
    resources = load_json(root / "resources.json")
    articles = load_ndjson(root / "articles.ndjson")
    failures = load_json(root / "failures.json")
    sitemap = load_json(root / "sitemap_audit.json")
    image_assets = validate_product_images(
        root,
        profiles,
        image_manifest,
        errors,
    )
    source_cache_retained = bool(
        manifest.get("postprocessing", {}).get("source_cache_retained")
    )
    inventory_path = root / "cache_inventory.ndjson"
    inventory: list[dict[str, Any]] = []
    if source_cache_retained:
        if inventory_path.is_file():
            inventory = load_ndjson(inventory_path)
        else:
            errors.append("source cache is retained but cache inventory is missing")
    else:
        redundant_paths = [
            inventory_path,
            root / "product_profiles.csv",
            root / "product_details",
            root / "article_details",
        ]
        for path in redundant_paths:
            if path.exists():
                errors.append(f"compact snapshot contains redundant path: {path.name}")
    with (root / "product_resource_links.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        links = list(csv.DictReader(file))

    product_ids = [str(item.get("product_id") or "") for item in profiles]
    resource_ids = [str(item.get("resource_id") or "") for item in resources]
    article_ids = [str(item.get("resource_id") or "") for item in articles]
    for label, values in (
        ("product", product_ids),
        ("resource", resource_ids),
        ("article", article_ids),
    ):
        duplicates = duplicate_values(values)
        if duplicates:
            errors.append(f"duplicate {label} IDs: {sorted(duplicates)[:5]}")
        if "" in values:
            errors.append(f"empty {label} ID")

    product_id_set = set(product_ids)
    resource_id_set = set(resource_ids)
    resources_by_id = {
        str(item["resource_id"]): item
        for item in resources
    }
    actual_links = {
        (row["product_id"], row["resource_id"], row["resource_type"])
        for row in links
    }
    for product_id, resource_id, _resource_type in actual_links:
        if product_id not in product_id_set:
            errors.append(f"link references unknown product: {product_id}")
        if resource_id not in resource_id_set:
            errors.append(f"link references unknown resource: {resource_id}")

    profile_links: set[tuple[str, str, str]] = set()
    group_types = {
        "downloads": "download",
        "articles": "article",
        "videos": "video",
    }
    for profile in profiles:
        product_id = str(profile["product_id"])
        for group, resource_type in group_types.items():
            ids = profile.get("support_resource_ids", {}).get(group, [])
            expected_count = profile.get("support_counts", {}).get(group)
            if expected_count != len(ids):
                errors.append(
                    f"support count mismatch: {product_id}/{group}: "
                    f"{expected_count} != {len(ids)}"
                )
            profile_links.update(
                (product_id, str(resource_id), resource_type)
                for resource_id in ids
            )
    if profile_links != actual_links:
        errors.append(
            "profile support IDs and product_resource_links.csv differ: "
            f"profile_only={len(profile_links - actual_links)}, "
            f"csv_only={len(actual_links - profile_links)}"
        )

    reverse_links: dict[str, set[str]] = {}
    for product_id, resource_id, _resource_type in actual_links:
        reverse_links.setdefault(resource_id, set()).add(product_id)
    allowed_provenance = {"source_metadata", "inferred"}
    for resource in resources:
        resource_id = str(resource["resource_id"])
        if set(resource.get("product_ids", [])) != reverse_links.get(
            resource_id, set()
        ):
            errors.append(f"resource product links differ: {resource_id}")
        if not resource.get("knowledge_type"):
            errors.append(f"resource has no knowledge_type: {resource_id}")
        if resource.get("knowledge_type_provenance") not in allowed_provenance:
            errors.append(f"invalid knowledge provenance: {resource_id}")
        if not resource.get("knowledge_type_evidence"):
            errors.append(f"resource has no classification evidence: {resource_id}")

    article_resource_ids = {
        str(item["resource_id"])
        for item in resources
        if item.get("resource_type") == "article"
    }
    if set(article_ids) != article_resource_ids:
        errors.append(
            "article export coverage differs from linked article resources: "
            f"missing={len(article_resource_ids - set(article_ids))}, "
            f"extra={len(set(article_ids) - article_resource_ids)}"
        )
    for article in articles:
        resource = resources_by_id.get(str(article["resource_id"]))
        if not resource:
            continue
        for field in (
            "knowledge_type",
            "knowledge_type_provenance",
            "knowledge_type_evidence",
            "product_ids",
            "data_categories",
        ):
            if article.get(field) != resource.get(field):
                errors.append(
                    f"article/resource metadata mismatch: "
                    f"{article['resource_id']}/{field}"
                )

    type_counts: dict[str, int] = {}
    knowledge_counts: dict[str, int] = {}
    for resource in resources:
        resource_type = str(resource["resource_type"])
        knowledge_type = str(resource["knowledge_type"])
        type_counts[resource_type] = type_counts.get(resource_type, 0) + 1
        knowledge_counts[knowledge_type] = knowledge_counts.get(knowledge_type, 0) + 1
    nonempty_bodies = sum(
        bool(item.get("article", {}).get("content_text")) for item in articles
    )

    expected_counts = {
        "category_nodes": len(categories),
        "catalog_products": len(profiles),
        "product_images": len(image_assets),
        "products_with_images": sum(
            bool(profile.get("images")) for profile in profiles
        ),
        "unique_resources": len(resources),
        "downloads": type_counts.get("download", 0),
        "articles": type_counts.get("article", 0),
        "videos": type_counts.get("video", 0),
        "product_resource_links": len(actual_links),
        "article_pages": len(articles),
        "article_bodies": nonempty_bodies,
        "empty_article_bodies": len(articles) - nonempty_bodies,
    }
    for key, actual in expected_counts.items():
        if counts.get(key) != actual:
            errors.append(f"manifest count mismatch: {key}: {counts.get(key)} != {actual}")
    if counts.get("knowledge_type_counts") != dict(sorted(knowledge_counts.items())):
        errors.append("manifest knowledge_type_counts differ from resources.json")
    if (
        counts.get("failed_product_details", 0)
        + counts.get("failed_product_images", 0)
        + counts.get("failed_article_pages", 0)
        != len(failures)
    ):
        errors.append("failure counts differ from failures.json")
    if counts.get("sitemap_product_urls") != len(sitemap["sitemap_product_urls"]):
        errors.append("sitemap URL count differs from sitemap_audit.json")
    if counts.get("stale_sitemap_product_urls") != len(
        sitemap["stale_sitemap_product_ids"]
    ):
        errors.append("stale sitemap count differs from sitemap_audit.json")

    if source_cache_retained:
        expected_inventory_count = len(profiles) + len(articles)
        if len(inventory) != expected_inventory_count:
            errors.append(
                f"cache inventory count mismatch: {len(inventory)} "
                f"!= {expected_inventory_count}"
            )
        validate_cache_inventory(root, inventory, errors)
    checksum_files = validate_checksums(root, errors)

    if errors:
        raise ValueError(
            f"{len(errors)} validation error(s):\n- " + "\n- ".join(errors[:50])
        )
    return {
        "products": len(profiles),
        "product_images": len(image_assets),
        "resources": len(resources),
        "links": len(actual_links),
        "article_pages": len(articles),
        "nonempty_article_bodies": nonempty_bodies,
        "cache_files": len(inventory),
        "checksum_files": checksum_files,
    }


def main() -> int:
    args = parse_args()
    summary = validate(args.root)
    print(json.dumps({"status": "ok", **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
