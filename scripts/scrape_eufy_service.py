#!/usr/bin/env python3
"""Export the Eufy service product catalog and S1 Pro support metadata."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import mimetypes
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

DEFAULT_SOURCE = "https://service.eufy.com/?ref=naviMenu#GCS_SE_008"
DEFAULT_OUTPUT_DIR = Path("data/reference/eufy_service")
DEFAULT_TARGET_ID = "a085g00000GjKGLAA3"
EXPECTED_TARGET = {
    "product_name": "eufy S1 Pro",
    "model_number": "T2080",
    "first_category": "RoboVac",
    "second_category": "iPath Navigation Series",
}
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
)


class NextDataParser(HTMLParser):
    """Extract the JSON payload from script#__NEXT_DATA__."""

    def __init__(self) -> None:
        super().__init__()
        self._capture = False
        self._parts: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self._capture = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._capture:
            self._capture = False

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._parts.append(data)

    def value(self) -> dict[str, Any]:
        if not self._parts:
            raise ValueError("script#__NEXT_DATA__ was not found")
        parsed = json.loads("".join(self._parts))
        if not isinstance(parsed, dict):
            raise TypeError("__NEXT_DATA__ is not a JSON object")
        return parsed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export Eufy service products and the RoboVac S1 Pro support index."
    )
    parser.add_argument(
        "--source",
        default=DEFAULT_SOURCE,
        help="Catalog page URL or local HTML file.",
    )
    parser.add_argument(
        "--detail-source",
        help="Optional S1 Pro detail page URL or local HTML file.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR}).",
    )
    parser.add_argument(
        "--product",
        help="Keep catalog rows containing this case-insensitive text.",
    )
    parser.add_argument(
        "--target-id",
        default=DEFAULT_TARGET_ID,
        help=f"Target product ID for detail extraction (default: {DEFAULT_TARGET_ID}).",
    )
    parser.add_argument(
        "--skip-target-details",
        action="store_true",
        help="Do not fetch the target product detail page.",
    )
    parser.add_argument(
        "--download-target-image",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Download the target product's primary image (default: enabled).",
    )
    parser.add_argument("--timeout", type=float, default=120, help="HTTP timeout in seconds.")
    return parser.parse_args()


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_http_with_curl(
    source: str, timeout: float
) -> tuple[bytes, str, str | None]:
    curl = shutil.which("curl")
    if not curl:
        raise RuntimeError("curl is unavailable for the HTTPS fallback")
    with tempfile.NamedTemporaryFile() as output:
        command = [
            curl,
            "--http1.1",
            "--location",
            "--compressed",
            "--fail",
            "--silent",
            "--show-error",
            "--retry",
            "3",
            "--retry-all-errors",
            "--retry-delay",
            "1",
            "--connect-timeout",
            str(min(timeout, 20)),
            "--max-time",
            str(timeout),
            "--user-agent",
            USER_AGENT,
            "--output",
            output.name,
            "--write-out",
            "%{url_effective}\n%{content_type}",
            source,
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            message = result.stderr.strip() or f"curl exited with {result.returncode}"
            raise RuntimeError(f"failed to fetch {source}: {message}")
        metadata = result.stdout.splitlines()
        if len(metadata) < 2:
            raise RuntimeError(f"curl returned incomplete metadata for {source}")
        content_type = metadata[-1].split(";", maxsplit=1)[0] or None
        return Path(output.name).read_bytes(), metadata[-2], content_type


def load_bytes(source: str, timeout: float) -> tuple[bytes, str, str | None]:
    parsed = urllib.parse.urlparse(source)
    if parsed.scheme in {"http", "https"}:
        request = urllib.request.Request(
            source,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Encoding": "identity",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return (
                    response.read(),
                    response.geturl(),
                    response.headers.get_content_type(),
                )
        except urllib.error.URLError as exc:
            try:
                return load_http_with_curl(source, timeout)
            except RuntimeError as fallback_exc:
                raise RuntimeError(
                    f"failed to fetch {source} with urllib ({exc}) and {fallback_exc}"
                ) from fallback_exc

    path = Path(urllib.request.url2pathname(parsed.path) if parsed.scheme == "file" else source)
    if not path.is_file():
        raise FileNotFoundError(f"source file does not exist: {path}")
    return path.read_bytes(), path.resolve().as_uri(), mimetypes.guess_type(path)[0]


def parse_next_data(content: bytes) -> dict[str, Any]:
    parser = NextDataParser()
    parser.feed(content.decode("utf-8"))
    return parser.value()


def page_props(next_data: dict[str, Any]) -> dict[str, Any]:
    props = next_data.get("props", {}).get("pageProps")
    if not isinstance(props, dict):
        raise TypeError("props.pageProps is missing from __NEXT_DATA__")
    return props


def detail_page_url(product_id: str) -> str:
    return f"https://service.eufy.com/product-description/{product_id}"


def normalize_product(raw: dict[str, Any], category_path: list[str]) -> dict[str, Any]:
    image_urls = [raw.get(f"picture{index}", "") for index in range(1, 6)]
    return {
        "product_id": raw.get("id"),
        "product_name": raw.get("name"),
        "model_number": raw.get("pn"),
        "brand": raw.get("brand"),
        "first_category": raw.get("firstCategory"),
        "second_category": raw.get("secondCategory"),
        "category_path": category_path,
        "source_product_url": raw.get("url"),
        "detail_page_url": detail_page_url(raw["id"]),
        "image_urls": [url for url in image_urls if url],
        "spec_parameters": raw.get("specParams"),
    }


def flatten_catalog(
    categories: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    category_rows: list[dict[str, Any]] = []
    product_rows: list[dict[str, Any]] = []

    def visit(node: dict[str, Any], parent_path: list[str]) -> None:
        name = str(node.get("name") or node.get("id") or "")
        path = [*parent_path, name]
        direct_products = node.get("products") or []
        subcategories = node.get("subcategories") or []
        category_rows.append(
            {
                "category_id": node.get("id"),
                "category_name": name,
                "category_path": path,
                "parent_category": parent_path[-1] if parent_path else None,
                "image_url": node.get("imageUrl"),
                "direct_product_count": len(direct_products),
                "subcategory_count": len(subcategories),
            }
        )
        product_rows.extend(normalize_product(product, path) for product in direct_products)
        for subcategory in subcategories:
            visit(subcategory, path)

    for category in categories.values():
        visit(category, [])

    ids = [product["product_id"] for product in product_rows]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate product IDs found in the catalog")
    return category_rows, product_rows


def product_matches(product: dict[str, Any], query: str) -> bool:
    haystack = " ".join(
        [
            str(product.get("product_id") or ""),
            str(product.get("product_name") or ""),
            str(product.get("model_number") or ""),
            str(product.get("first_category") or ""),
            str(product.get("second_category") or ""),
        ]
    )
    return query.casefold() in haystack.casefold()


def validate_target(product: dict[str, Any]) -> None:
    failures = [
        f"{key}={product.get(key)!r}, expected {expected!r}"
        for key, expected in EXPECTED_TARGET.items()
        if product.get(key) != expected
    ]
    if failures:
        raise ValueError("target product identity check failed: " + "; ".join(failures))


def normalize_data_categories(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [
        {
            "group_name": item.get("dataCategoryGroupName"),
            "category_name": item.get("dataCategoryName"),
            "category_label": item.get("dataCategoryLabel"),
        }
        for item in (raw or [])
    ]


def normalize_support_data(raw: dict[str, Any]) -> dict[str, Any]:
    downloads = [
        {
            "title": item.get("title"),
            "download_url": item.get("downloadLink"),
            "language": item.get("language"),
            "manual_language": item.get("manualLanguage"),
            "created_at": item.get("createdDate"),
            "view_count": item.get("viewCount"),
        }
        for item in raw.get("downloads", [])
    ]
    faqs = [
        {
            "article_id": item.get("id"),
            "title": item.get("title"),
            "url_name": item.get("urlName"),
            "article_url": (
                "https://service.eufy.com/article-description/"
                + urllib.parse.quote(str(item.get("urlName") or ""), safe="-")
            ),
            "view_count": int(item.get("viewCount") or 0),
            "like_count": int(item.get("likeCount") or 0),
            "last_published_at": item.get("LastPublishedDate"),
            "data_categories": normalize_data_categories(item.get("dataCategories")),
        }
        for item in raw.get("faqs", [])
    ]
    videos = [
        {
            "title": item.get("title"),
            "video_url": item.get("videoLink"),
            "thumbnail_url": item.get("videoImage"),
            "url_name": item.get("urlName"),
            "record_type": item.get("recordType"),
            "language": item.get("language"),
            "manual_language": item.get("manualLanguage"),
            "view_count": item.get("viewCount"),
            "like_count": item.get("likeCount"),
            "data_categories": normalize_data_categories(item.get("dataCategories")),
        }
        for item in raw.get("videos", [])
    ]
    return {
        "downloads": downloads,
        "notices": raw.get("notices", []),
        "faqs": faqs,
        "videos": videos,
        "parameters": raw.get("parameters", []),
    }


def write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_catalog_csv(path: Path, products: list[dict[str, Any]]) -> None:
    fields = [
        "product_id",
        "product_name",
        "model_number",
        "brand",
        "first_category",
        "second_category",
        "category_path",
        "source_product_url",
        "detail_page_url",
        "image_urls",
        "spec_parameters",
    ]
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for product in products:
            row = dict(product)
            for field in ("category_path", "image_urls", "spec_parameters"):
                row[field] = json.dumps(row[field], ensure_ascii=False, separators=(",", ":"))
            writer.writerow(row)


def download_target_image(
    image_url: str,
    output_dir: Path,
    timeout: float,
) -> tuple[Path, str, str | None]:
    content, _, content_type = load_bytes(image_url, timeout)
    if not content_type or not content_type.startswith("image/"):
        raise ValueError(f"target image returned unexpected content type: {content_type}")
    suffix = mimetypes.guess_extension(content_type) or ".img"
    if suffix == ".jpe":
        suffix = ".jpg"
    path = output_dir / f"s1_pro{suffix}"
    path.write_bytes(content)
    return path, sha256_bytes(content), content_type


def file_checksum(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def main() -> int:
    args = parse_args()
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    collected_at = datetime.now(timezone.utc).isoformat()

    catalog_bytes, resolved_source, _ = load_bytes(args.source, args.timeout)
    catalog_next_data = parse_next_data(catalog_bytes)
    catalog_props = page_props(catalog_next_data)
    categories = catalog_props.get("sfProductCategories")
    if not isinstance(categories, dict):
        raise TypeError("sfProductCategories is missing from the catalog page")
    category_rows, all_products = flatten_catalog(categories)

    products = all_products
    if args.product:
        products = [product for product in products if product_matches(product, args.product)]
        if not products:
            raise ValueError(f"no products matched --product {args.product!r}")

    targets = [
        product for product in all_products if product["product_id"] == args.target_id
    ]
    if len(targets) != 1:
        raise ValueError(f"expected one target product {args.target_id}, found {len(targets)}")
    target = targets[0]
    if args.target_id == DEFAULT_TARGET_ID:
        validate_target(target)

    catalog_payload = {
        "schema_version": 1,
        "collected_at_utc": collected_at,
        "source": {
            "canonical_url": DEFAULT_SOURCE,
            "requested_url": args.source,
            "resolved_url": resolved_source,
            "source_sha256": sha256_bytes(catalog_bytes),
            "next_build_id": catalog_next_data.get("buildId"),
            "locale": catalog_props.get("shopConfig", {}).get("locale"),
        },
        "filters": {"product_query": args.product},
        "counts": {
            "top_level_categories": len(categories),
            "category_nodes": len(category_rows),
            "all_products": len(all_products),
            "exported_products": len(products),
        },
        "categories": category_rows,
        "products": products,
    }

    catalog_json_path = output_dir / "products.json"
    catalog_csv_path = output_dir / "products.csv"
    write_json(catalog_json_path, catalog_payload)
    write_catalog_csv(catalog_csv_path, products)

    detail_metadata: dict[str, Any] | None = None
    if not args.skip_target_details:
        requested_detail_source = args.detail_source or target["detail_page_url"]
        detail_bytes, resolved_detail_source, _ = load_bytes(
            requested_detail_source, args.timeout
        )
        detail_next_data = parse_next_data(detail_bytes)
        detail_props = page_props(detail_next_data)
        detail_wrapper = detail_props.get("sfProductInfo")
        if not isinstance(detail_wrapper, dict) or not isinstance(
            detail_wrapper.get("data"), dict
        ):
            raise ValueError("sfProductInfo.data is missing from the target detail page")
        detail_raw = detail_wrapper["data"]
        detail_product = detail_raw.get("product", {})
        if detail_product.get("id") != args.target_id:
            raise ValueError("detail page product ID does not match the catalog target")
        support = normalize_support_data(detail_raw)
        detail_metadata = {
            "canonical_url": target["detail_page_url"],
            "requested_url": requested_detail_source,
            "resolved_url": resolved_detail_source,
            "source_sha256": sha256_bytes(detail_bytes),
            "next_build_id": detail_next_data.get("buildId"),
            "counts": {key: len(value) for key, value in support.items()},
        }
        target_payload: dict[str, Any] = {
            "schema_version": 1,
            "collected_at_utc": collected_at,
            "identity_guard": {
                "accepted_product_id": DEFAULT_TARGET_ID,
                "accepted_model_number": "T2080",
                "accepted_category": "RoboVac",
                "excluded_same_name_models": [
                    {
                        "product_name": "Wearable Breast Pump S1 Pro",
                        "model_number": "T8D04",
                    },
                    {
                        "product_name": "eufy Bottle Washer S1 Pro",
                        "model_number": "T6010",
                    },
                ],
            },
            "source": detail_metadata,
            "product": target,
            "support": support,
        }
        write_json(output_dir / "s1_pro.json", target_payload)

    image_metadata: dict[str, Any] | None = None
    if args.download_target_image:
        image_urls = target.get("image_urls") or []
        if not image_urls:
            raise ValueError("target product has no primary image URL")
        image_path, image_sha256, image_content_type = download_target_image(
            image_urls[0], output_dir, args.timeout
        )
        image_metadata = {
            "path": image_path.name,
            "source_url": image_urls[0],
            "content_type": image_content_type,
            "sha256": image_sha256,
        }

    generated_paths = [catalog_json_path, catalog_csv_path]
    target_json_path = output_dir / "s1_pro.json"
    if target_json_path.exists() and not args.skip_target_details:
        generated_paths.append(target_json_path)
    if image_metadata:
        generated_paths.append(output_dir / image_metadata["path"])

    manifest = {
        "schema_version": 1,
        "collected_at_utc": collected_at,
        "catalog_source": catalog_payload["source"],
        "target_detail_source": detail_metadata,
        "target_image": image_metadata,
        "generated_files": [
            {
                "path": path.name,
                "bytes": path.stat().st_size,
                "sha256": file_checksum(path),
            }
            for path in generated_paths
        ],
    }
    manifest_path = output_dir / "manifest.json"
    write_json(manifest_path, manifest)
    checksum_paths = [*generated_paths, manifest_path]
    (output_dir / "SHA256SUMS").write_text(
        "".join(f"{file_checksum(path)}  {path.name}\n" for path in checksum_paths),
        encoding="ascii",
    )

    print(
        json.dumps(
            {
                "output_dir": str(output_dir),
                "category_nodes": len(category_rows),
                "all_products": len(all_products),
                "exported_products": len(products),
                "target_product": {
                    "product_id": target["product_id"],
                    "product_name": target["product_name"],
                    "model_number": target["model_number"],
                },
                "support_counts": (
                    detail_metadata.get("counts") if detail_metadata else None
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, TypeError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
