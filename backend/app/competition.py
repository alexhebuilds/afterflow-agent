"""Validated import of private competition assets into read-only runtime tables."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import (
    AuthorizedDealer,
    Chunk,
    Document,
    ErrorCode,
    QueryExample,
    QueryExampleProduct,
    SandboxOrder,
    SandboxOrderLine,
)
from app.official_knowledge import (
    COMPETITION_LAYER,
    DUPLICATE_VISIBILITY,
    OFFICIAL_LAYER,
    PUBLIC_VISIBILITY,
    content_fingerprint,
)

EXPECTED_FILES = {
    "tickets.jsonl",
    "orders.jsonl",
    "knowledge.jsonl",
    "query_examples.jsonl",
    "dealers.jsonl",
}
QUERY_EXAMPLE_KEYS = {
    "query_example_id",
    "source_knowledge_id",
    "source_sheet",
    "source_row",
    "query_text",
    "domain",
    "category_path",
    "product_numbers",
    "route_hint",
    "hint_method",
    "hint_version",
    "visibility",
    "source_sha256",
    "dataset_sha256",
    "query_index_version",
    "usage_scope",
    "active",
}


def normalize_dealer_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(
        "".join(character if character.isalnum() else " " for character in normalized).split()
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_number} is not valid JSON") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path.name}:{line_number} must contain a JSON object")
            records.append(record)
    return records


def load_assets(folder: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    folder = folder.resolve()
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 2:
        raise ValueError("Unsupported competition dataset schema")
    source_sha = manifest.get("source", {}).get("sha256", "")
    if not isinstance(source_sha, str) or len(source_sha) != 64:
        raise ValueError("Manifest source SHA-256 is missing or invalid")
    file_entries = manifest.get("files", [])
    if {entry.get("path") for entry in file_entries} != EXPECTED_FILES:
        raise ValueError("Manifest does not contain the expected normalized assets")

    assets: dict[str, list[dict[str, Any]]] = {}
    for entry in file_entries:
        name = entry["path"]
        path = (folder / name).resolve()
        if path.parent != folder or not path.is_file():
            raise ValueError(f"Unsafe or missing asset path: {name}")
        if sha256_file(path) != entry.get("sha256"):
            raise ValueError(f"Asset SHA-256 mismatch: {name}")
        records = read_jsonl(path)
        if len(records) != entry.get("records"):
            raise ValueError(f"Asset record count mismatch: {name}")
        assets[name] = records
    return manifest, assets


CODE_PATTERN = r"(?:EB\d{1,2}[A-Z]?|E\d{1,2}[A-Z]?|\d{4})"

# 产品类别（category_path[0] 一级目录）到稳定枚举的映射；用于「类别-型号-错误码」分层消歧。
CATEGORY_BY_ROOT = {
    "clean": "robovac",
    "mom & baby": "breast_pump",
    "security": "security",
}


def category_from_path(category_path: list[str]) -> str:
    root = (category_path[0] if category_path else "").strip().casefold()
    return CATEGORY_BY_ROOT.get(root, "unknown")


def extract_error_codes(title: str) -> list[tuple[str, str]]:
    """从 RoboVac QA title 抽取 (code, meaning) 列表。

    覆盖 S1 Pro 的 E/EB 系列（含 E5A/E7K/EB1K 字母后缀）与 Omni/X10 的四位数字
    语音码。仅接受「锚点 + 码 + 释义」齐全的条目；型号（E25/E28）不在此锚点语境。
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(codes: str, meaning: str) -> None:
        meaning = meaning.strip()
        for raw in codes.split("/"):
            code = raw.strip().upper()
            if code and re.fullmatch(CODE_PATTERN, code, re.I) and code not in seen:
                seen.add(code)
                out.append((code, meaning))

    # 1) has E41: xxx / has EB1K: xxx / has 6040/6041/6042 Error: xxx
    has_pat = re.compile(
        r"\bhas\b\s+(?P<codes>" + CODE_PATTERN + r"(?:/" + CODE_PATTERN + r")*)"
        r"\s*(?:Error|warning)?\s*[:：]\s*"
        r"(?P<meaning>[^./]+?)(?=(?:\.\s*(?:Click|Please|If|Task|Gyroscope|Infrared|Lidar)"
        r"|\s*/\s*[A-Z]|\s*$))",
        re.I,
    )
    for match in has_pat.finditer(title):
        add(match.group("codes"), match.group("meaning"))

    # 2) has Abnormal alert: EB1F 释义 / has Abnormal alert: E5G: 释义
    alert_pat = re.compile(
        r"\bAbnormal\s+alert\s*[:：]\s*(?P<codes>" + CODE_PATTERN + r")\s*[:：]?\s*"
        r"(?P<meaning>[^./]+?)(?=(?:\.\s*(?:Click|Please)|\s*/\s*[A-Z]|\s*$))",
        re.I,
    )
    for match in alert_pat.finditer(title):
        add(match.group("codes"), match.group("meaning"))

    # 3) reports a warning 6011: xxx
    warning_pat = re.compile(
        r"\breports?\s+a\s+warning\s+(?P<codes>\d{4})\s*[:：]\s*"
        r"(?P<meaning>[^./]+?)(?=(?:\.\s*Click|\s*/\s*[A-Z]|\s*$))",
        re.I,
    )
    for match in warning_pat.finditer(title):
        add(match.group("codes"), match.group("meaning"))

    return out


def code_family(code: str) -> str:
    """错误码家族：E（机器人）/ EB（基站）/ numeric（老款语音码）。"""
    if re.fullmatch(r"E\d{1,2}[A-Z]?", code):
        return "E"
    if re.fullmatch(r"EB\d{1,2}[A-Z]?", code):
        return "EB"
    return "numeric"


def import_dataset(db: Session, folder: Path) -> dict[str, Any]:
    manifest, assets = load_assets(folder)
    source_sha = manifest["source"]["sha256"]
    orders = assets["orders.jsonl"]
    knowledge = assets["knowledge.jsonl"]
    query_examples = assets["query_examples.jsonl"]
    dealers = assets["dealers.jsonl"]
    expected = manifest["counts"]
    order_line_count = sum(len(order.get("line_items", [])) for order in orders)
    runtime_knowledge = [item for item in knowledge if item.get("runtime_eligible") is True]
    official_hashes = set(
        db.scalars(
            select(Document.content_sha256).where(
                Document.source_layer == OFFICIAL_LAYER,
                Document.visibility == PUBLIC_VISIBILITY,
                Document.content_sha256 != "",
            )
        )
    )
    if (
        len(orders) != expected.get("orders")
        or order_line_count != expected.get("order_lines")
        or len(knowledge) != expected.get("knowledge")
        or len(runtime_knowledge) != expected.get("runtime_knowledge")
        or len(query_examples) != expected.get("query_examples")
        or len(dealers) != expected.get("dealers")
    ):
        raise ValueError("Manifest domain counts do not match normalized assets")

    runtime_by_id = {item["knowledge_id"]: item for item in runtime_knowledge}
    query_index_versions = set()
    hint_methods = set()
    hint_versions = set()
    source_ids = set()
    for item in query_examples:
        if set(item) != QUERY_EXAMPLE_KEYS:
            raise ValueError("Query example contains unsupported or missing fields")
        source = runtime_by_id.get(item["source_knowledge_id"])
        if source is None:
            raise ValueError("Query example source is not runtime-visible knowledge")
        if item["source_knowledge_id"] in source_ids:
            raise ValueError("Query example source is duplicated")
        source_ids.add(item["source_knowledge_id"])
        product_numbers = item["product_numbers"]
        if (
            item["query_text"] != source["title"]
            or item["domain"] != source["domain"]
            or item["source_sheet"] != source["source_sheet"]
            or item["source_row"] != source["source_row"]
            or item["category_path"] != source["category_path"]
            or item["visibility"] != "public"
            or item["usage_scope"] != "understanding_support"
            or item["active"] is not True
            or item["route_hint"] not in {"usage", "troubleshoot", "other"}
            or item["source_sha256"] != source_sha
            or item["dataset_sha256"] != source_sha
            or not isinstance(product_numbers, list)
            or not product_numbers
            or len(product_numbers) != len(set(product_numbers))
            or product_numbers != source["product_numbers"]
        ):
            raise ValueError("Query example does not match its visible source contract")
        query_index_versions.add(item["query_index_version"])
        hint_methods.add(item["hint_method"])
        hint_versions.add(item["hint_version"])
    if source_ids != set(runtime_by_id):
        raise ValueError("Query examples do not cover all runtime-visible knowledge")
    if (
        len(query_index_versions) != 1
        or len(hint_methods) != 1
        or len(hint_versions) != 1
    ):
        raise ValueError("Query examples must share one method and version set")
    understanding_support = manifest.get("understanding_support", {})
    if (
        understanding_support.get("hint_method") != next(iter(hint_methods))
        or understanding_support.get("hint_version") != next(iter(hint_versions))
        or understanding_support.get("query_index_version")
        != next(iter(query_index_versions))
        or understanding_support.get("usage_scope") != "understanding_support"
        or understanding_support.get("source_records") != len(knowledge)
        or understanding_support.get("visible_source_records") != len(runtime_knowledge)
        or understanding_support.get("derived_records") != len(query_examples)
    ):
        raise ValueError("Manifest understanding-support contract does not match assets")

    db.execute(delete(QueryExampleProduct))
    db.execute(delete(QueryExample))
    competition_documents = select(Document.id).where(Document.kind == "competition_qa")
    db.execute(delete(Chunk).where(Chunk.document_id.in_(competition_documents)))
    db.execute(delete(Document).where(Document.kind == "competition_qa"))
    db.execute(delete(SandboxOrderLine))
    db.execute(delete(SandboxOrder))
    db.execute(delete(AuthorizedDealer))
    db.execute(delete(ErrorCode))

    order_lines = []
    for order in orders:
        order_ref = order["order_ref"]
        db.add(
            SandboxOrder(
                order_ref=order_ref,
                shipping_address=order.get("shipping_address"),
                source_rows=order["source_rows"],
                data_classification=order["data_classification"],
                dataset_sha256=source_sha,
            )
        )
        for line in order["line_items"]:
            order_lines.append(
                SandboxOrderLine(
                    id=line["line_id"],
                    order_ref=order_ref,
                    source_row=line["source_row"],
                    source_number=line.get("source_number"),
                    sku=line.get("sku"),
                    product_description=line.get("product_description"),
                    quantity=line.get("quantity"),
                    purchase_date=line.get("purchase_date"),
                    warranty_end_date=line.get("warranty_end_date"),
                    order_status=line.get("order_status"),
                    carrier=line.get("carrier"),
                    tracking_number=line.get("tracking_number"),
                    tracking_status=line.get("tracking_status"),
                    shipped_at=line.get("shipped_at"),
                    amount=line.get("amount"),
                )
            )
    db.flush()
    db.add_all(order_lines)

    for dealer in dealers:
        db.add(
            AuthorizedDealer(
                id=dealer["dealer_id"],
                country=dealer["country"],
                canonical_name=dealer["canonical_name"],
                casefold_name=dealer["casefold_name"],
                normalized_name=dealer["normalized_name"],
                aliases=dealer["aliases"],
                source_rows=dealer["source_rows"],
                match_policy=dealer["match_policy"],
                dataset_sha256=source_sha,
            )
        )

    chunks = []
    error_codes: dict[str, dict[str, Any]] = {}
    duplicate_knowledge = 0
    for item in runtime_knowledge:
        document_id = item["knowledge_id"]
        sheet = quote(item["source_sheet"], safe="")
        fingerprint = content_fingerprint(item["title"], item["content"])
        visibility = (
            DUPLICATE_VISIBILITY if fingerprint in official_hashes else PUBLIC_VISIBILITY
        )
        duplicate_knowledge += int(visibility == DUPLICATE_VISIBILITY)
        db.add(
            Document(
                id=document_id,
                title=item["title"],
                url=f"competition://{source_sha}/{sheet}",
                kind="competition_qa",
                source_layer=COMPETITION_LAYER,
                source_record_id=document_id,
                language="en",
                sha256=source_sha,
                content_sha256=fingerprint,
                knowledge_type="qa",
                product_ids=[],
                product_numbers=item["product_numbers"],
                product_category=category_from_path(item["category_path"]),
                visibility=visibility,
                source_row=item["source_row"],
                dataset_sha256=source_sha,
            )
        )
        chunks.append(
            Chunk(
                id=f"{document_id}:1",
                document_id=document_id,
                page=item["source_row"],
                content=f"{item['title']}\n{item['content']}",
            )
        )
        for code, meaning in extract_error_codes(item["title"]):
            entry = error_codes.setdefault(
                code,
                {
                    "meaning": meaning,
                    "product_category": category_from_path(item["category_path"]),
                    "product_numbers": set(),
                    "knowledge_ids": set(),
                    "source_rows": set(),
                },
            )
            entry["product_numbers"].update(item["product_numbers"])
            entry["knowledge_ids"].add(document_id)
            entry["source_rows"].add(item["source_row"])
    db.flush()
    db.add_all(chunks)
    db.flush()

    query_example_products = []
    for item in query_examples:
        db.add(
            QueryExample(
                id=item["query_example_id"],
                source_knowledge_id=item["source_knowledge_id"],
                query_text=item["query_text"],
                domain=item["domain"],
                route_hint=item["route_hint"],
                hint_method=item["hint_method"],
                hint_version=item["hint_version"],
                visibility=item["visibility"],
                source_sha256=item["source_sha256"],
                dataset_sha256=item["dataset_sha256"],
                query_index_version=item["query_index_version"],
                usage_scope=item["usage_scope"],
                active=item["active"],
                source_row=item["source_row"],
            )
        )
        query_example_products.extend(
            QueryExampleProduct(
                query_example_id=item["query_example_id"],
                product_number=product_number,
            )
            for product_number in item["product_numbers"]
        )
    db.flush()
    db.add_all(query_example_products)
    for code, entry in error_codes.items():
        db.add(
            ErrorCode(
                code=code,
                code_family=code_family(code),
                meaning=entry["meaning"],
                product_category=entry["product_category"],
                product_numbers=sorted(entry["product_numbers"]),
                knowledge_ids=sorted(entry["knowledge_ids"]),
                source_rows=sorted(entry["source_rows"]),
                dataset_sha256=source_sha,
            )
        )

    return {
        "source_sha256": source_sha,
        "orders": len(orders),
        "order_lines": order_line_count,
        "dealers": len(dealers),
        "knowledge_indexed": len(runtime_knowledge),
        "knowledge_excluded": len(knowledge) - len(runtime_knowledge),
        "knowledge_duplicate_shadowed": duplicate_knowledge,
        "query_examples_indexed": len(query_examples),
        "query_index_version": next(iter(query_index_versions)),
        "error_codes_indexed": len(error_codes),
        "tickets_imported": 0,
        "attachments_imported": 0,
        "mode": "read_only_competition_sandbox",
    }
