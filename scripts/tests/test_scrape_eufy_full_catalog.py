from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

from scrape_eufy_full_catalog import classify_resource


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


if __name__ == "__main__":
    unittest.main()
