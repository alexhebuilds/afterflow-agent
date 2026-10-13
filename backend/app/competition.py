"""Validated import of private competition assets into read-only runtime tables."""

from __future__ import annotations

import hashlib
import json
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
    SandboxOrder,
    SandboxOrderLine,
)

EXPECTED_FILES = {
    "tickets.jsonl",
    "orders.jsonl",
    "knowledge.jsonl",
    "dealers.jsonl",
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
    if manifest.get("schema_version") != 1:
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


def import_dataset(db: Session, folder: Path) -> dict[str, Any]:
    manifest, assets = load_assets(folder)
    source_sha = manifest["source"]["sha256"]
    orders = assets["orders.jsonl"]
    knowledge = assets["knowledge.jsonl"]
    dealers = assets["dealers.jsonl"]
    expected = manifest["counts"]
    order_line_count = sum(len(order.get("line_items", [])) for order in orders)
    runtime_knowledge = [item for item in knowledge if item.get("runtime_eligible") is True]
    if (
        len(orders) != expected.get("orders")
        or order_line_count != expected.get("order_lines")
        or len(knowledge) != expected.get("knowledge")
        or len(runtime_knowledge) != expected.get("runtime_knowledge")
        or len(dealers) != expected.get("dealers")
    ):
        raise ValueError("Manifest domain counts do not match normalized assets")

    competition_documents = select(Document.id).where(Document.kind == "competition_qa")
    db.execute(delete(Chunk).where(Chunk.document_id.in_(competition_documents)))
    db.execute(delete(Document).where(Document.kind == "competition_qa"))
    db.execute(delete(SandboxOrderLine))
    db.execute(delete(SandboxOrder))
    db.execute(delete(AuthorizedDealer))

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
    for item in runtime_knowledge:
        document_id = item["knowledge_id"]
        sheet = quote(item["source_sheet"], safe="")
        db.add(
            Document(
                id=document_id,
                title=item["title"],
                url=f"competition://{source_sha}/{sheet}",
                kind="competition_qa",
                language="en",
                sha256=source_sha,
                product_numbers=item["product_numbers"],
                visibility="public",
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
    db.flush()
    db.add_all(chunks)

    return {
        "source_sha256": source_sha,
        "orders": len(orders),
        "order_lines": order_line_count,
        "dealers": len(dealers),
        "knowledge_indexed": len(runtime_knowledge),
        "knowledge_excluded": len(knowledge) - len(runtime_knowledge),
        "tickets_imported": 0,
        "attachments_imported": 0,
        "mode": "read_only_competition_sandbox",
    }
