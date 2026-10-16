#!/usr/bin/env python3
"""Normalize the private competition workbook into isolated JSONL assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import re
import shutil
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = (
    ROOT / "【黑客松智能服务赛道】工具资料包" / "黑客松智能服务赛题资料.xlsx"
)
DEFAULT_OUTPUT = ROOT / "var/competition/normalized"
PARSER_VERSION = "1.3.0"
QUERY_HINT_METHOD = "rule_v1"
QUERY_HINT_VERSION = "query-route-2026.10.16.1"

TICKET_HEADERS = (
    "产品线",
    "产品名",
    "客户首封邮件内容",
    "订单号",
    "SKU",
    "附件(把附件下载下来)",
    "咨询场景",
)
ORDER_HEADERS = (
    "No.",
    "订单号",
    "SKU",
    "Product Description",
    "QTY",
    "购买日期",
    "质保结束日期",
    "订单地址",
    "订单状态",
    "物流承运商",
    "物流单号",
    "物流状态",
    "发货日期",
    "订单金额",
)
KNOWLEDGE_HEADERS = (
    "First degree directory",
    "Second degree directory",
    "Third degree directory",
    "Title",
    "Content",
    "Type",
    "Status",
    "Consumer Visible",
    "PN",
    "PDT",
)
DEALER_HEADERS = ("country", "seller")

ORDER_REF = re.compile(r"Anker\d{3}", re.IGNORECASE)
URL_REF = re.compile(r"(?:https?://|mailto:)[^\s<>\"']+")
PLACEHOLDERS = {"", "/", "-", "n/a", "none", "用户未提供需询问"}
DOMAIN_BY_DIRECTORY = {
    "clean": "clean",
    "security": "security",
    "mom & baby": "mom_baby",
}
TROUBLESHOOT_HINTS = (
    "can't",
    "cannot",
    "couldn't",
    "doesn't",
    "does not",
    "failed",
    "failure",
    "incorrect",
    "issue",
    "malfunction",
    "not able",
    "not connect",
    "not detecting",
    "not dispensing",
    "not function",
    "not responding",
    "not working",
    "not ",
    "offline",
    "problem",
    "stuck",
    "unable",
    "won't",
    "error",
    "abnormal",
    "anomaly",
    "broken",
    "damaged",
    "disconnect",
    "leak",
    "loud noise",
    "missing",
    "poor ",
    "stopped",
    "troubleshoot",
)
USAGE_HINTS = (
    "can i ",
    "do i need",
    "does ",
    "how can i",
    "how do i",
    "how often",
    "how to",
    "is it possible",
    "what is",
    "what should i know",
    "when should",
    "where can i",
    "where is",
    "which ",
    "compatible",
    "difference between",
    "install",
    "set up",
    "setup",
    "support ",
    "use ",
    "using ",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return unicodedata.normalize("NFKC", str(value)).replace("\r\n", "\n").strip()


def optional_text(value: Any) -> str | None:
    result = text(value)
    return None if result.casefold() in PLACEHOLDERS else result


def decimal_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, Decimal)):
        return format(Decimal(str(value)), "f")
    return text(value)


def compact(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def normalized_seller(value: str) -> str:
    normalized = compact(value).casefold()
    return " ".join(
        "".join(
            character if character.isalnum() else " " for character in normalized
        ).split()
    )


def hyperlink_resource_type(target: str) -> str:
    path = target.casefold().split("?", 1)[0].rstrip(">])")
    if path.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
        return "image"
    if path.endswith((".mp4", ".mov", ".webm")):
        return "video"
    if path.startswith("mailto:"):
        return "email"
    return "page"


def source_links(sheet: Worksheet, row: int, columns: int) -> list[dict[str, Any]]:
    links = []
    seen = set()
    for column in range(1, columns + 1):
        cell = sheet.cell(row, column)
        cell_text = text(cell.value)
        targets = []
        if cell.hyperlink:
            targets.append(text(cell.hyperlink.target or cell.hyperlink.location))
        targets.extend(match.rstrip(".,;)>]}") for match in URL_REF.findall(cell_text))
        for target in targets:
            if not target or target in seen:
                continue
            seen.add(target)
            links.append(
                {
                    "source_cell": cell.coordinate,
                    "target": target,
                    "resource_type": hyperlink_resource_type(target),
                    "target_present_in_cell_text": target in cell_text,
                }
            )
    return links


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]
    return f"{prefix}-{digest}"


def validate_headers(sheet: Worksheet, expected: tuple[str, ...]) -> None:
    actual = tuple(
        text(sheet.cell(1, column).value) for column in range(1, len(expected) + 1)
    )
    if actual != expected:
        raise ValueError(
            f"{sheet.title}: unexpected headers; expected {expected!r}, got {actual!r}"
        )


def populated_rows(sheet: Worksheet, columns: int) -> list[int]:
    return [
        row
        for row in range(2, sheet.max_row + 1)
        if any(
            sheet.cell(row, column).value not in (None, "")
            for column in range(1, columns + 1)
        )
    ]


def expanded_values(sheet: Worksheet, columns: int) -> dict[tuple[int, int], Any]:
    values = {
        (row, column): sheet.cell(row, column).value
        for row in range(1, sheet.max_row + 1)
        for column in range(1, columns + 1)
    }
    for merged in sheet.merged_cells.ranges:
        if merged.min_col > columns:
            continue
        inherited = sheet.cell(merged.min_row, merged.min_col).value
        for row in range(merged.min_row, merged.max_row + 1):
            for column in range(merged.min_col, min(merged.max_col, columns) + 1):
                values[(row, column)] = inherited
    return values


def extract_attachments(
    sheet: Worksheet, output: Path
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]]]:
    by_row: dict[int, list[dict[str, Any]]] = defaultdict(list)
    all_items: list[dict[str, Any]] = []
    folder = output / "attachments"
    folder.mkdir(parents=True, mode=0o700)
    for sequence, image in enumerate(sheet._images, 1):
        row = image.anchor._from.row + 1
        column = image.anchor._from.col + 1
        if column != 6:
            raise ValueError(
                f"{sheet.title}: image {sequence} is outside attachment column F"
            )
        raw = image._data()
        extension = (image.format or "bin").casefold()
        extension = "jpg" if extension == "jpeg" else extension
        attachment_id = f"ticket-r{row}-a{len(by_row[row]) + 1}"
        filename = f"{attachment_id}.{extension}"
        path = folder / filename
        path.write_bytes(raw)
        path.chmod(0o600)
        item = {
            "attachment_id": attachment_id,
            "source_cell": f"F{row}",
            "filename": filename,
            "media_type": mimetypes.guess_type(filename)[0]
            or "application/octet-stream",
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "redaction_status": "provided_anonymized",
            "file_safety_status": "unscanned",
            "usage_scope": "competition_evaluation",
            "evaluation_eligible": True,
            "runtime_eligible": False,
        }
        by_row[row].append(item)
        all_items.append(item)
    return by_row, all_items


def parse_tickets(
    sheet: Worksheet, attachment_map: dict[int, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    validate_headers(sheet, TICKET_HEADERS)
    records = []
    for row in populated_rows(sheet, len(TICKET_HEADERS)):
        values = [sheet.cell(row, column).value for column in range(1, 8)]
        raw_order = optional_text(values[3])
        parsed_order = (
            raw_order if raw_order and ORDER_REF.fullmatch(raw_order) else None
        )
        raw_scenario = text(values[6])
        intent = {
            "Shipping inquiry": "shipping",
            "Troubleshooting/Product usage": "troubleshooting_or_product_usage",
        }.get(raw_scenario, "unmapped")
        records.append(
            {
                "ticket_id": f"ticket-r{row}",
                "case_group_id": f"ticket-r{row}",
                "source_sheet": sheet.title,
                "source_row": row,
                "product_line": optional_text(values[0]),
                "product_name": optional_text(values[1]),
                "customer_message": text(values[2]),
                "order_reference_raw": raw_order,
                "order_ref": parsed_order,
                "sku": optional_text(values[4]),
                "scenario_raw": raw_scenario,
                "intent": intent,
                "attachments": attachment_map.get(row, []),
                "source_links": source_links(sheet, row, len(TICKET_HEADERS)),
                "redaction_status": "provided_anonymized",
                "annotation_status": "unlabeled",
                "usage_scope": "competition_evaluation",
                "evaluation_eligible": True,
            }
        )
    return records


def parse_orders(sheet: Worksheet) -> list[dict[str, Any]]:
    validate_headers(sheet, ORDER_HEADERS)
    values = expanded_values(sheet, len(ORDER_HEADERS))
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in populated_rows(sheet, len(ORDER_HEADERS)):
        order_ref = text(values[(row, 2)])
        if not ORDER_REF.fullmatch(order_ref):
            raise ValueError(
                f"{sheet.title}: row {row} has invalid order reference {order_ref!r}"
            )
        line = {
            "line_id": f"{order_ref}-r{row}",
            "source_row": row,
            "source_number": optional_text(values[(row, 1)]),
            "sku": optional_text(values[(row, 3)]),
            "product_description": optional_text(values[(row, 4)]),
            "quantity": optional_text(values[(row, 5)]),
            "purchase_date": optional_text(values[(row, 6)]),
            "warranty_end_date": optional_text(values[(row, 7)]),
            "order_status": optional_text(values[(row, 9)]),
            "carrier": optional_text(values[(row, 10)]),
            "tracking_number": optional_text(values[(row, 11)]),
            "tracking_status": optional_text(values[(row, 12)]),
            "shipped_at": optional_text(values[(row, 13)]),
            "amount": decimal_text(values[(row, 14)]),
        }
        grouped[order_ref].append(
            {
                **line,
                "_address": optional_text(values[(row, 8)]),
            }
        )

    orders = []
    for order_ref, raw_lines in grouped.items():
        addresses = list(
            dict.fromkeys(line["_address"] for line in raw_lines if line["_address"])
        )
        if len(addresses) > 1:
            raise ValueError(f"{sheet.title}: {order_ref} has conflicting addresses")
        lines = [
            {key: value for key, value in line.items() if key != "_address"}
            for line in raw_lines
        ]
        orders.append(
            {
                "order_ref": order_ref,
                "source_sheet": sheet.title,
                "source_rows": [line["source_row"] for line in lines],
                "shipping_address": addresses[0] if addresses else None,
                "line_items": lines,
                "data_classification": "synthetic_business_fixture",
            }
        )
    return orders


def knowledge_domain(first_directory: str) -> str:
    return DOMAIN_BY_DIRECTORY.get(compact(first_directory).casefold(), "other")


def query_route_hint(title: str) -> str:
    normalized = compact(title).casefold()
    if any(term in normalized for term in TROUBLESHOOT_HINTS):
        return "troubleshoot"
    if any(term in normalized for term in USAGE_HINTS):
        return "usage"
    return "other"


def parse_knowledge(sheet: Worksheet) -> list[dict[str, Any]]:
    validate_headers(sheet, KNOWLEDGE_HEADERS)
    records = []
    for row in populated_rows(sheet, len(KNOWLEDGE_HEADERS)):
        values = [text(sheet.cell(row, column).value) for column in range(1, 11)]
        category_path = values[:3]
        visible = values[7].casefold() == "visible"
        published = values[6].casefold() == "published"
        title = values[3]
        records.append(
            {
                "knowledge_id": stable_id("knowledge", sheet.title, str(row), title),
                "source_sheet": sheet.title,
                "source_row": row,
                "domain": knowledge_domain(values[0]),
                "category_path": category_path,
                "title": title,
                "content": values[4],
                "source_type": values[5],
                "source_status": values[6],
                "consumer_visibility": values[7],
                "product_numbers": [
                    part.strip() for part in values[8].split(";") if part.strip()
                ],
                "product_team": values[9],
                "source_links": source_links(sheet, row, len(KNOWLEDGE_HEADERS)),
                "runtime_eligible": visible and published,
                "usage_scope": "runtime_knowledge"
                if visible and published
                else "internal_only",
            }
        )
    return records


def derive_query_examples(
    knowledge: list[dict[str, Any]],
    source_sha256: str,
) -> tuple[list[dict[str, Any]], str]:
    index_version = f"query-examples.{source_sha256[:12]}.{QUERY_HINT_VERSION}"
    records = []
    for item in knowledge:
        if not item["runtime_eligible"]:
            continue
        if not item["product_numbers"]:
            raise ValueError(
                f"{item['knowledge_id']}: runtime knowledge has no confirmed product number"
            )
        records.append(
            {
                "query_example_id": stable_id(
                    "query-example",
                    item["knowledge_id"],
                    item["title"],
                ),
                "source_knowledge_id": item["knowledge_id"],
                "source_sheet": item["source_sheet"],
                "source_row": item["source_row"],
                "query_text": item["title"],
                "domain": item["domain"],
                "category_path": item["category_path"],
                "product_numbers": item["product_numbers"],
                "route_hint": query_route_hint(item["title"]),
                "hint_method": QUERY_HINT_METHOD,
                "hint_version": QUERY_HINT_VERSION,
                "visibility": "public",
                "source_sha256": source_sha256,
                "dataset_sha256": source_sha256,
                "query_index_version": index_version,
                "usage_scope": "understanding_support",
                "active": True,
            }
        )
    return records, index_version


def parse_dealers(sheet: Worksheet) -> tuple[list[dict[str, Any]], int]:
    validate_headers(sheet, DEALER_HEADERS)
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    source_count = 0
    for row in populated_rows(sheet, len(DEALER_HEADERS)):
        source_count += 1
        country = compact(text(sheet.cell(row, 1).value)).upper()
        seller = compact(text(sheet.cell(row, 2).value))
        if not country or not seller:
            raise ValueError(f"{sheet.title}: row {row} has an incomplete dealer")
        key = (country, seller.casefold())
        if key not in grouped:
            grouped[key] = {
                "dealer_id": stable_id("dealer", *key),
                "country": country,
                "canonical_name": seller,
                "casefold_name": key[1],
                "normalized_name": normalized_seller(seller),
                "aliases": [],
                "source_rows": [],
                "match_policy": "country_exact_then_casefold_name",
            }
        record = grouped[key]
        record["source_rows"].append(row)
        if seller != record["canonical_name"] and seller not in record["aliases"]:
            record["aliases"].append(seller)
    return list(grouped.values()), source_count


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> dict[str, Any]:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    path.chmod(0o600)
    return {
        "path": path.name,
        "records": len(records),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def missing_counts(
    records: list[dict[str, Any]], fields: tuple[str, ...]
) -> dict[str, int]:
    return {
        field: sum(record.get(field) in (None, "", []) for record in records)
        for field in fields
    }


def prepare(input_path: Path, output_dir: Path) -> dict[str, Any]:
    input_path = input_path.resolve()
    output_dir = output_dir.resolve()
    if not input_path.is_file():
        raise FileNotFoundError(input_path)
    source_sha = sha256_file(input_path)
    workbook = load_workbook(input_path, data_only=True)
    required_sheets = {
        "客诉工单信息",
        "订单信息",
        "eufy Robovacs Q&A",
        "eufy Breast Pump Q&A",
        "经销商信息",
    }
    if set(workbook.sheetnames) != required_sheets:
        raise ValueError(f"Unexpected workbook sheets: {workbook.sheetnames!r}")

    staging = output_dir.parent / f".{output_dir.name}.tmp"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, mode=0o700)
    try:
        attachment_map, attachments = extract_attachments(
            workbook["客诉工单信息"], staging
        )
        tickets = parse_tickets(workbook["客诉工单信息"], attachment_map)
        orders = parse_orders(workbook["订单信息"])
        knowledge = [
            *parse_knowledge(workbook["eufy Robovacs Q&A"]),
            *parse_knowledge(workbook["eufy Breast Pump Q&A"]),
        ]
        query_examples, query_index_version = derive_query_examples(
            knowledge, source_sha
        )
        dealers, dealer_source_count = parse_dealers(workbook["经销商信息"])

        order_refs = {order["order_ref"].casefold() for order in orders}
        ticket_order_labels = [
            ticket["order_reference_raw"]
            for ticket in tickets
            if ticket["order_reference_raw"] is not None
        ]
        non_placeholder_labels = [
            label
            for label in ticket_order_labels
            if label.casefold() not in PLACEHOLDERS and label != "用户未提供需询问"
        ]
        parsed_ticket_refs = [
            ticket["order_ref"] for ticket in tickets if ticket["order_ref"]
        ]
        matched_ticket_refs = [
            order_ref
            for order_ref in parsed_ticket_refs
            if order_ref.casefold() in order_refs
        ]
        channel_notes = [
            label for label in non_placeholder_labels if not ORDER_REF.fullmatch(label)
        ]
        duplicate_titles = Counter(
            compact(item["title"]).casefold() for item in knowledge
        )
        duplicate_title_groups = sum(count > 1 for count in duplicate_titles.values())
        ticket_links = [link for item in tickets for link in item["source_links"]]
        knowledge_links = [link for item in knowledge for link in item["source_links"]]

        files = [
            write_jsonl(staging / "tickets.jsonl", tickets),
            write_jsonl(staging / "orders.jsonl", orders),
            write_jsonl(staging / "knowledge.jsonl", knowledge),
            write_jsonl(staging / "query_examples.jsonl", query_examples),
            write_jsonl(staging / "dealers.jsonl", dealers),
        ]
        manifest = {
            "schema_version": 2,
            "parser_version": PARSER_VERSION,
            "created_at_utc": datetime.now(UTC).isoformat(),
            "source": {
                "filename": input_path.name,
                "bytes": input_path.stat().st_size,
                "sha256": source_sha,
            },
            "counts": {
                "tickets": len(tickets),
                "ticket_attachments": len(attachments),
                "orders": len(orders),
                "order_lines": sum(len(order["line_items"]) for order in orders),
                "knowledge": len(knowledge),
                "runtime_knowledge": sum(
                    item["runtime_eligible"] for item in knowledge
                ),
                "internal_only_knowledge": sum(
                    not item["runtime_eligible"] for item in knowledge
                ),
                "query_examples": len(query_examples),
                "dealer_source_rows": dealer_source_count,
                "dealers": len(dealers),
                "dealer_countries": len({dealer["country"] for dealer in dealers}),
            },
            "relations": {
                "ticket_non_placeholder_order_labels": len(non_placeholder_labels),
                "ticket_parsed_order_refs": len(parsed_ticket_refs),
                "ticket_matched_order_refs": len(matched_ticket_refs),
                "ticket_unmatched_order_refs": len(parsed_ticket_refs)
                - len(matched_ticket_refs),
                "ticket_channel_notes": len(channel_notes),
            },
            "source_links": {
                "ticket_links": len(ticket_links),
                "knowledge_links": len(knowledge_links),
                "knowledge_resource_types": dict(
                    sorted(
                        Counter(
                            link["resource_type"] for link in knowledge_links
                        ).items()
                    )
                ),
                "targets_not_present_in_cell_text": sum(
                    not link["target_present_in_cell_text"]
                    for link in [*ticket_links, *knowledge_links]
                ),
            },
            "quality": {
                "knowledge_duplicate_title_groups": duplicate_title_groups,
                "knowledge_domains": dict(
                    sorted(Counter(item["domain"] for item in knowledge).items())
                ),
                "query_example_route_hints": dict(
                    sorted(
                        Counter(item["route_hint"] for item in query_examples).items()
                    )
                ),
                "query_examples_without_product": sum(
                    not item["product_numbers"] for item in query_examples
                ),
                "dealer_duplicate_rows_removed": dealer_source_count - len(dealers),
                "ticket_missing": missing_counts(
                    tickets, ("product_name", "customer_message", "sku")
                ),
                "knowledge_missing": missing_counts(
                    knowledge, ("title", "content", "product_numbers")
                ),
            },
            "privacy": {
                "classification": "restricted_competition_data",
                "source_anonymization_status": "provided_anonymized",
                "manifest_contains_customer_text": False,
                "attachments_redaction_status": "provided_anonymized",
                "attachments_file_safety_status": "unscanned",
                "evaluation_eligible": True,
                "output_directory_mode": "0700",
                "file_mode": "0600",
            },
            "understanding_support": {
                "hint_method": QUERY_HINT_METHOD,
                "hint_version": QUERY_HINT_VERSION,
                "query_index_version": query_index_version,
                "usage_scope": "understanding_support",
                "source_records": len(knowledge),
                "visible_source_records": sum(
                    item["runtime_eligible"] for item in knowledge
                ),
                "derived_records": len(query_examples),
            },
            "limitations": [
                "Order references, addresses, and tracking numbers are synthetic fixtures, not a live order API.",
                "Historical tickets are evaluation-only and must not be indexed as authoritative answers.",
                "Consumer Invisible knowledge is retained for audit but excluded from runtime ingestion.",
                "Tickets and attachments were provided anonymized and are eligible for competition evaluation, but remain unlabelled.",
                "Attachments require file-safety checks before model processing and are not runtime knowledge.",
                "Dealer matching requires exact country filtering; fuzzy names may only return candidates.",
                "Refund, exchange, warranty, or shipment completion still requires human or external-system confirmation.",
            ],
            "files": files,
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        manifest_path.chmod(0o600)
        if output_dir.exists():
            shutil.rmtree(output_dir)
        staging.rename(output_dir)
        output_dir.chmod(0o700)
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        workbook.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize the private competition workbook into isolated JSONL assets."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    manifest = prepare(args.input, args.output)
    print(
        json.dumps(
            {
                "output": str(args.output.resolve()),
                "source_sha256": manifest["source"]["sha256"],
                "counts": manifest["counts"],
                "relations": manifest["relations"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
