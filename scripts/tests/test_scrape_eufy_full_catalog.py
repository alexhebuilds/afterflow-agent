from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

from scrape_eufy_full_catalog import (
    RateLimiter,
    attach_product_images,
    build_coverage_report,
    classify_resource,
    fetch_product_image,
    load_existing_articles,
    merge_resources,
    product_image_requests,
)


class KnowledgeClassificationTest(unittest.TestCase):
    def test_source_category_has_priority_for_article(self) -> None:
        resource = classify_resource(
            {
                "resource_type": "article",
                "title": "Camera setup problem",
                "data_categories": [
                    {"category_name": "External_troubleshooting"},
                    {"category_name": "Eufy_Security_Get_Started"},
                ],
            }
        )

        self.assertEqual(resource["knowledge_type"], "troubleshooting")
        self.assertEqual(
            resource["knowledge_type_provenance"], "source_metadata"
        )
        self.assertEqual(
            resource["knowledge_type_evidence"],
            "data_category=External_troubleshooting",
        )

    def test_download_title_is_marked_as_inferred(self) -> None:
        resource = classify_resource(
            {
                "resource_type": "download",
                "title": "V1_T8161_QSG_PL",
            }
        )

        self.assertEqual(resource["knowledge_type"], "quick_start")
        self.assertEqual(resource["knowledge_type_provenance"], "inferred")
        self.assertIn("title_pattern=", resource["knowledge_type_evidence"])

    def test_video_record_type_is_source_metadata(self) -> None:
        resource = classify_resource(
            {
                "resource_type": "video",
                "record_type": "Video",
                "title": "How to connect",
            }
        )

        self.assertEqual(resource["knowledge_type"], "video")
        self.assertEqual(
            resource["knowledge_type_provenance"], "source_metadata"
        )
        self.assertEqual(resource["knowledge_type_evidence"], "record_type=Video")

    def test_unknown_download_uses_explicit_fallback(self) -> None:
        resource = classify_resource(
            {
                "resource_type": "download",
                "title": "T1234 Reference",
            }
        )

        self.assertEqual(resource["knowledge_type"], "other_document")
        self.assertEqual(resource["knowledge_type_provenance"], "inferred")
        self.assertEqual(
            resource["knowledge_type_evidence"],
            "resource_type=download",
        )


class ProductProfileTest(unittest.TestCase):
    def test_detail_parameters_are_written_to_product_profile(self) -> None:
        parameters = [
            {
                "id": "parameter-1",
                "property": "Battery",
                "value": "6500mAh",
            }
        ]
        products = [
            {
                "product_id": "product-1",
                "product_name": "Test Product",
                "spec_parameters": None,
            }
        ]
        details = [
            {
                "product_id": "product-1",
                "support": {
                    "downloads": [],
                    "articles": [],
                    "videos": [],
                    "notices": [],
                    "parameters": parameters,
                },
                "source": {"source_sha256": "abc123"},
            }
        ]

        resources, links, profiles = merge_resources(products, details)

        self.assertEqual(resources, [])
        self.assertEqual(links, [])
        self.assertEqual(profiles[0]["images"], [])
        self.assertEqual(profiles[0]["spec_parameters"], parameters)
        self.assertEqual(
            profiles[0]["field_availability"]["specifications"],
            "published",
        )

        report = build_coverage_report(profiles, resources, [], [])
        self.assertEqual(
            report["field_coverage"]["specifications"],
            {"present": 1, "missing": 0, "coverage_percent": 100.0},
        )

    def test_compact_snapshot_reuses_current_article_export(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [
                {"resource_id": "article-current", "article": {"content_text": "ok"}},
                {"resource_id": "article-stale", "article": {"content_text": "old"}},
            ]
            (root / "articles.ndjson").write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )
            resources = [
                {
                    "resource_id": "article-current",
                    "resource_type": "article",
                }
            ]

            articles = load_existing_articles(root, resources)

        self.assertEqual(
            [item["resource_id"] for item in articles],
            ["article-current"],
        )

    def test_product_image_is_verified_stored_and_resumed(self) -> None:
        profiles = [
            {
                "product_id": "product-1",
                "image_urls": ["https://support.eufy.com/product.png\u2063"],
                "field_availability": {"images": "not_published"},
            }
        ]
        request = product_image_requests(profiles)[0]
        self.assertEqual(
            request["source_url"],
            "https://support.eufy.com/product.png",
        )
        stream = io.BytesIO()
        Image.new("RGB", (12, 8), "white").save(stream, format="PNG")
        content = stream.getvalue()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch(
                "scrape_eufy_full_catalog.fetch_with_metadata",
                return_value=(
                    content,
                    "https://support.eufy.com/product.png",
                    "image/png",
                ),
            ) as fetch:
                asset = fetch_product_image(
                    request,
                    root,
                    timeout=5,
                    limiter=RateLimiter(0),
                    resume=True,
                )
            fetch.assert_called_once()
            self.assertEqual(asset["media_type"], "image/png")
            self.assertEqual(asset["bytes"], len(content))
            self.assertEqual((asset["width"], asset["height"]), (12, 8))
            self.assertTrue((root / asset["relative_path"]).is_file())

            with patch(
                "scrape_eufy_full_catalog.fetch_with_metadata",
                side_effect=AssertionError("resume should not fetch"),
            ):
                resumed = fetch_product_image(
                    request,
                    root,
                    timeout=5,
                    limiter=RateLimiter(0),
                    resume=True,
                )

        self.assertEqual(resumed["sha256"], asset["sha256"])
        attach_product_images(profiles, [asset])
        self.assertEqual(profiles[0]["images"], [asset])
        self.assertEqual(
            profiles[0]["field_availability"]["images"],
            "published",
        )

    def test_product_image_rejects_untrusted_source(self) -> None:
        profiles = [
            {
                "product_id": "product-1",
                "image_urls": ["https://example.com/product.png"],
            }
        ]

        with self.assertRaisesRegex(ValueError, "untrusted"):
            product_image_requests(profiles)


if __name__ == "__main__":
    unittest.main()
