from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

from prepare_competition_data import (
    DEALER_HEADERS,
    KNOWLEDGE_HEADERS,
    ORDER_HEADERS,
    TICKET_HEADERS,
    normalized_seller,
    prepare,
    query_route_hint,
)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class CompetitionDataPreparationTest(unittest.TestCase):
    def build_fixture(self, folder: Path) -> Path:
        workbook = Workbook()
        tickets = workbook.active
        tickets.title = "客诉工单信息"
        tickets.append(TICKET_HEADERS)
        tickets.append(
            [
                "Anker eufy",
                "S1 Pro",
                "Virtual customer message",
                "Anker001",
                "T2080",
                None,
                "Shipping inquiry",
            ]
        )
        tickets.append(
            [
                "Anker eufy",
                "S1 Pro",
                "Reseller support request",
                "Reseller（提供12个月质保）",
                "/",
                None,
                "Troubleshooting/Product usage",
            ]
        )
        tickets["C2"].hyperlink = "https://example.com/ticket-evidence.png"
        image_path = folder / "fixture.png"
        Image.new("RGB", (8, 8), "white").save(image_path)
        attachment = SpreadsheetImage(str(image_path))
        attachment.anchor = "F3"
        tickets.add_image(attachment)

        orders = workbook.create_sheet("订单信息")
        orders.append(ORDER_HEADERS)
        orders.append(
            [
                "1",
                "Anker001",
                "T2080",
                "Robot",
                1,
                "2026-01-01",
                "2027-01-01",
                "Virtual address",
                "shipped",
                "carrier",
                "tracking-1",
                "delivered",
                "2026-01-02",
                100,
            ]
        )
        orders.append(
            [
                "2",
                None,
                "KIT-1",
                "Accessory kit",
                1,
                None,
                "2027-01-01",
                None,
                "shipped",
                None,
                None,
                None,
                "2026-01-03",
                20,
            ]
        )
        orders.merge_cells("B2:B3")
        orders.merge_cells("H2:H3")

        robovac = workbook.create_sheet("eufy Robovacs Q&A")
        robovac.append(KNOWLEDGE_HEADERS)
        robovac.append(
            [
                "Clean",
                "Robot",
                "S1 Pro",
                "Shared title",
                "Visible answer",
                "QA",
                "Published",
                "Visible",
                "T2080",
                "Robot PDT",
            ]
        )
        robovac["E2"].hyperlink = "https://example.com/robot-guide.mp4"

        breast_pump = workbook.create_sheet("eufy Breast Pump Q&A")
        breast_pump.append(KNOWLEDGE_HEADERS)
        breast_pump.append(
            [
                "Mom & Baby",
                "Pump",
                "S1 Pro",
                "Shared title",
                "Internal answer",
                "QA",
                "Published",
                "Invisible",
                "T8D04",
                "Baby PDT",
            ]
        )
        breast_pump.append(
            [
                "Security",
                "SoloCam",
                "S340",
                "Camera stays offline",
                "Visible security answer",
                "QA",
                "Published",
                "Visible",
                "T8170",
                "Edge Security",
            ]
        )

        dealers = workbook.create_sheet("经销商信息")
        dealers.append(DEALER_HEADERS)
        dealers.append(["US", "Best Buy"])
        dealers.append(["us", "best buy"])

        path = folder / "fixture.xlsx"
        workbook.save(path)
        workbook.close()
        return path

    def test_normalizes_domains_without_promoting_private_records(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = self.build_fixture(folder)
            output = folder / "normalized"

            manifest = prepare(source, output)

            self.assertEqual(
                manifest["counts"],
                {
                    "tickets": 2,
                    "ticket_attachments": 1,
                    "orders": 1,
                    "order_lines": 2,
                    "knowledge": 3,
                    "runtime_knowledge": 2,
                    "internal_only_knowledge": 1,
                    "query_examples": 2,
                    "dealer_source_rows": 2,
                    "dealers": 1,
                    "dealer_countries": 1,
                },
            )
            self.assertEqual(manifest["relations"]["ticket_channel_notes"], 1)
            self.assertEqual(manifest["relations"]["ticket_parsed_order_refs"], 1)
            self.assertEqual(manifest["relations"]["ticket_matched_order_refs"], 1)

            orders = read_jsonl(output / "orders.jsonl")
            self.assertEqual(orders[0]["source_rows"], [2, 3])
            self.assertEqual(len(orders[0]["line_items"]), 2)
            self.assertEqual(orders[0]["shipping_address"], "Virtual address")

            tickets = read_jsonl(output / "tickets.jsonl")
            self.assertIsNone(tickets[1]["order_ref"])
            self.assertEqual(
                tickets[1]["order_reference_raw"], "Reseller(提供12个月质保)"
            )
            self.assertEqual(tickets[1]["case_group_id"], "ticket-r3")
            self.assertEqual(tickets[1]["redaction_status"], "provided_anonymized")
            self.assertEqual(tickets[1]["annotation_status"], "unlabeled")
            self.assertTrue(tickets[1]["evaluation_eligible"])
            self.assertEqual(tickets[1]["attachments"][0]["source_cell"], "F3")
            self.assertEqual(
                tickets[1]["attachments"][0]["redaction_status"],
                "provided_anonymized",
            )
            self.assertEqual(
                tickets[1]["attachments"][0]["file_safety_status"],
                "unscanned",
            )
            self.assertTrue(tickets[1]["attachments"][0]["evaluation_eligible"])
            self.assertFalse(tickets[1]["attachments"][0]["runtime_eligible"])
            self.assertTrue((output / "attachments" / "ticket-r3-a1.png").is_file())
            self.assertEqual(
                tickets[0]["source_links"],
                [
                    {
                        "source_cell": "C2",
                        "target": "https://example.com/ticket-evidence.png",
                        "resource_type": "image",
                        "target_present_in_cell_text": False,
                    }
                ],
            )

            knowledge = read_jsonl(output / "knowledge.jsonl")
            self.assertTrue(knowledge[0]["runtime_eligible"])
            self.assertFalse(knowledge[1]["runtime_eligible"])
            self.assertEqual(knowledge[0]["domain"], "clean")
            self.assertEqual(knowledge[1]["domain"], "mom_baby")
            self.assertEqual(knowledge[2]["domain"], "security")
            self.assertEqual(knowledge[0]["source_links"][0]["resource_type"], "video")

            query_examples = read_jsonl(output / "query_examples.jsonl")
            self.assertEqual(len(query_examples), 2)
            self.assertEqual(
                {item["source_knowledge_id"] for item in query_examples},
                {knowledge[0]["knowledge_id"], knowledge[2]["knowledge_id"]},
            )
            self.assertEqual(
                {item["route_hint"] for item in query_examples},
                {"other", "troubleshoot"},
            )
            self.assertTrue(all(item["active"] for item in query_examples))
            self.assertTrue(
                all(
                    item["usage_scope"] == "understanding_support"
                    for item in query_examples
                )
            )
            self.assertEqual(
                manifest["understanding_support"]["derived_records"],
                manifest["counts"]["runtime_knowledge"],
            )

            dealers = read_jsonl(output / "dealers.jsonl")
            self.assertEqual(dealers[0]["source_rows"], [2, 3])
            self.assertEqual(
                dealers[0]["match_policy"], "country_exact_then_casefold_name"
            )

            manifest_text = (output / "manifest.json").read_text(encoding="utf-8")
            self.assertNotIn("Virtual customer message", manifest_text)
            self.assertNotIn("Internal answer", manifest_text)
            self.assertEqual(
                manifest["privacy"]["source_anonymization_status"],
                "provided_anonymized",
            )
            self.assertTrue(manifest["privacy"]["evaluation_eligible"])
            self.assertEqual(manifest["source_links"]["ticket_links"], 1)
            self.assertEqual(manifest["source_links"]["knowledge_links"], 1)
            self.assertEqual(
                manifest["source_links"]["knowledge_resource_types"],
                {"video": 1},
            )
            self.assertEqual(
                normalized_seller("شركة حلول نون للتسويق الإلكتروني"),
                "شركة حلول نون للتسويق الإلكتروني",
            )

    def test_query_route_hint_is_deterministic_and_conservative(self) -> None:
        self.assertEqual(query_route_hint("How do I set up my camera?"), "usage")
        self.assertEqual(query_route_hint("Why is my camera offline?"), "troubleshoot")
        self.assertEqual(query_route_hint("Why is the motor not charging?"), "troubleshoot")
        self.assertEqual(query_route_hint("General product introduction"), "other")
        self.assertEqual(
            query_route_hint("Why is my camera offline?"),
            query_route_hint("Why is my camera offline?"),
        )


if __name__ == "__main__":
    unittest.main()
