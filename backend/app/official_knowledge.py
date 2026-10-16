"""Validated, versioned ingestion of public eufy support article bodies."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import Chunk, Document

IMPORT_CONTRACT_VERSION = "eufy-official-knowledge.v1"
OFFICIAL_KIND = "official_article"
OFFICIAL_LAYER = "official"
COMPETITION_LAYER = "competition"
PUBLIC_VISIBILITY = "public"
DUPLICATE_VISIBILITY = "duplicate_shadow"
ARCHIVED_VISIBILITY = "archived"
EMPTY_VISIBILITY = "source_empty"
REQUIRED_FILES = ("articles.ndjson", "product_profiles.json", "manifest.json")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ProductProfile:
    product_id: str
    product_number: str
    first_category: str


@dataclass(frozen=True)
class OfficialArticle:
    resource_id: str
    title: str
    content: str
    url: str
    source_sha256: str
    source_bytes: int
    product_ids: tuple[str, ...]
    product_numbers: tuple[str, ...]
    first_categories: tuple[str, ...]
    knowledge_type: str
    published_at: datetime | None
    fetched_at: datetime
    content_sha256: str

    @property
    def document_id(self) -> str:
        return f"eufy:{self.resource_id}:{self.source_sha256[:16]}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_evidence_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def content_fingerprint(title: str, content: str) -> str:
    evidence = normalize_evidence_text(f"{title}\n{content}")
    return hashlib.sha256(evidence.encode("utf-8")).hexdigest()


def _normalized_body(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in value.splitlines()]
    compact: list[str] = []
    for line in lines:
        if line or (compact and compact[-1]):
            compact.append(line)
    return "\n".join(compact).strip()


def split_article(
    title: str,
    content: str,
    *,
    max_chars: int = 1400,
    overlap_chars: int = 160,
) -> list[str]:
    """Split one article deterministically while retaining useful local overlap."""

    if max_chars < 400:
        raise ValueError("max_chars must be at least 400")
    if overlap_chars < 0 or overlap_chars >= max_chars // 2:
        raise ValueError("overlap_chars must be non-negative and less than half max_chars")
    text = _normalized_body(content)
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(text):
        hard_end = min(len(text), start + max_chars)
        end = hard_end
        if hard_end < len(text):
            minimum = start + max_chars // 2
            boundaries = []
            for marker in ("\n\n", "\n", ". ", "? ", "! ", "; "):
                position = text.rfind(marker, minimum, hard_end)
                if position >= minimum:
                    boundaries.append(position + len(marker))
            if boundaries:
                end = max(boundaries)
        piece = text[start:end].strip()
        if piece:
            chunks.append(f"{title}\n{piece}")
        if end >= len(text):
            break
        next_start = max(start + 1, end - overlap_chars)
        while next_start < end and text[next_start].isspace():
            next_start += 1
        start = next_start
    return chunks


def _parse_datetime(value: Any, field: str, *, required: bool) -> datetime | None:
    if value in (None, ""):
        if required:
            raise ValueError(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO datetime string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not a valid datetime") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _load_checksums(folder: Path) -> dict[str, str]:
    checksum_path = folder / "SHA256SUMS"
    if not checksum_path.is_file():
        raise FileNotFoundError(checksum_path)
    checksums: dict[str, str] = {}
    for line_number, line in enumerate(checksum_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not SHA256_PATTERN.fullmatch(parts[0]):
            raise ValueError(f"SHA256SUMS:{line_number} is invalid")
        checksums[parts[1].lstrip("*")] = parts[0]
    missing = set(REQUIRED_FILES).difference(checksums)
    if missing:
        raise ValueError(f"SHA256SUMS is missing required files: {sorted(missing)}")
    for name in REQUIRED_FILES:
        path = folder / name
        if not path.is_file():
            raise FileNotFoundError(path)
        if sha256_file(path) != checksums[name]:
            raise ValueError(f"Official knowledge SHA-256 mismatch: {name}")
    return {name: checksums[name] for name in REQUIRED_FILES}


def _dataset_version(checksums: dict[str, str]) -> str:
    payload = json.dumps(
        {
            "contract": IMPORT_CONTRACT_VERSION,
            "files": checksums,
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_profiles(path: Path) -> dict[str, ProductProfile]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("product_profiles.json must contain an array")
    profiles: dict[str, ProductProfile] = {}
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"product_profiles.json:{index} must contain an object")
        product_id = str(item.get("product_id") or "").strip()
        product_number = str(item.get("model_number") or "").strip().upper()
        first_category = str(item.get("first_category") or "").strip()
        if not product_id or not product_number or not first_category:
            raise ValueError(f"product_profiles.json:{index} has incomplete identity fields")
        if product_id in profiles:
            raise ValueError(f"Duplicate product profile: {product_id}")
        profiles[product_id] = ProductProfile(
            product_id=product_id,
            product_number=product_number,
            first_category=first_category,
        )
    return profiles


def _load_articles(
    path: Path,
    profiles: dict[str, ProductProfile],
) -> list[OfficialArticle]:
    articles: list[OfficialArticle] = []
    resource_ids: set[str] = set()
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"articles.ndjson:{line_number} is not valid JSON") from exc
            if not isinstance(item, dict) or item.get("schema_version") != 2:
                raise ValueError(f"articles.ndjson:{line_number} has an unsupported schema")
            resource_id = str(item.get("resource_id") or "").strip()
            if not resource_id or resource_id in resource_ids:
                raise ValueError(f"articles.ndjson:{line_number} has an invalid resource_id")
            resource_ids.add(resource_id)

            source = item.get("source")
            article = item.get("article")
            if not isinstance(source, dict) or not isinstance(article, dict):
                raise ValueError(f"articles.ndjson:{line_number} is missing source/article")
            source_sha = str(source.get("source_sha256") or "")
            source_bytes = source.get("source_bytes")
            url = str(source.get("resolved_url") or source.get("requested_url") or "").strip()
            title = _normalized_body(str(article.get("title") or ""))
            content = _normalized_body(str(article.get("content_text") or ""))
            knowledge_type = str(item.get("knowledge_type") or "").strip()
            product_ids_raw = item.get("product_ids")
            if (
                not SHA256_PATTERN.fullmatch(source_sha)
                or not isinstance(source_bytes, int)
                or source_bytes <= 0
                or not url.startswith(("https://", "http://"))
                or not title
                or not knowledge_type
                or not isinstance(product_ids_raw, list)
                or not product_ids_raw
            ):
                raise ValueError(f"articles.ndjson:{line_number} has incomplete source metadata")
            product_ids = tuple(dict.fromkeys(str(value) for value in product_ids_raw))
            unknown = [product_id for product_id in product_ids if product_id not in profiles]
            if unknown:
                raise ValueError(
                    f"articles.ndjson:{line_number} links unknown products: {unknown[:3]}"
                )
            product_numbers = tuple(
                sorted({profiles[product_id].product_number for product_id in product_ids})
            )
            first_categories = tuple(
                sorted({profiles[product_id].first_category for product_id in product_ids})
            )
            articles.append(
                OfficialArticle(
                    resource_id=resource_id,
                    title=title,
                    content=content,
                    url=url,
                    source_sha256=source_sha,
                    source_bytes=source_bytes,
                    product_ids=product_ids,
                    product_numbers=product_numbers,
                    first_categories=first_categories,
                    knowledge_type=knowledge_type,
                    published_at=_parse_datetime(
                        article.get("last_published_at"),
                        f"articles.ndjson:{line_number}.article.last_published_at",
                        required=False,
                    ),
                    fetched_at=_parse_datetime(
                        item.get("fetched_at_utc"),
                        f"articles.ndjson:{line_number}.fetched_at_utc",
                        required=True,
                    ),
                    content_sha256=(
                        content_fingerprint(title, content) if content else ""
                    ),
                )
            )
    return articles


def load_official_snapshot(
    folder: Path,
) -> tuple[dict[str, Any], dict[str, str], str, list[OfficialArticle]]:
    folder = folder.resolve()
    checksums = _load_checksums(folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 2:
        raise ValueError("Unsupported eufy official snapshot schema")
    profiles = _load_profiles(folder / "product_profiles.json")
    articles = _load_articles(folder / "articles.ndjson", profiles)
    counts = manifest.get("counts", {})
    bodies = sum(bool(article.content) for article in articles)
    if (
        len(profiles) != counts.get("catalog_products")
        or len(articles) != counts.get("article_pages")
        or bodies != counts.get("article_bodies")
        or len(articles) - bodies != counts.get("empty_article_bodies")
    ):
        raise ValueError("Official snapshot counts do not match validated files")
    return manifest, checksums, _dataset_version(checksums), articles


def _product_category(categories: tuple[str, ...]) -> str | None:
    normalized = {value.strip().casefold() for value in categories if value.strip()}
    if len(normalized) != 1:
        return None
    category = next(iter(normalized))
    aliases = {
        "robovac": "robovac",
        "wearable breast pump": "breast_pump",
        "battery camera": "security",
        "security system": "security",
        "alarm system": "security",
        "poe nvr": "security",
        "smart floodlight": "security",
        "smart lock": "security",
        "video doorbell": "security",
        "wall light series": "security",
        "wired cam": "security",
    }
    if category in aliases:
        return aliases[category]
    slug = re.sub(r"[^a-z0-9]+", "_", category).strip("_")
    return slug[:20] or None


def _competition_content_hash(db: Session, document: Document) -> str:
    if document.content_sha256:
        return document.content_sha256
    chunk = db.scalar(
        select(Chunk)
        .where(Chunk.document_id == document.id)
        .order_by(Chunk.page, Chunk.id)
        .limit(1)
    )
    if chunk is None:
        return ""
    return content_fingerprint("", chunk.content)


def import_official_knowledge(
    db: Session,
    folder: Path,
    *,
    max_chars: int = 1400,
    overlap_chars: int = 160,
) -> dict[str, Any]:
    """Import the verified snapshot and retain prior source versions as archives."""

    manifest, checksums, dataset_sha, articles = load_official_snapshot(folder)
    current_document_ids = {article.document_id for article in articles}
    existing_official = list(
        db.scalars(
            select(Document).where(
                or_(
                    Document.source_layer == OFFICIAL_LAYER,
                    Document.kind == OFFICIAL_KIND,
                )
            )
        )
    )
    archived_versions = 0
    for document in existing_official:
        document.source_layer = OFFICIAL_LAYER
        if document.id not in current_document_ids:
            document.visibility = ARCHIVED_VISIBILITY
            archived_versions += 1

    nonempty = [article for article in articles if article.content]
    by_content: dict[str, list[OfficialArticle]] = defaultdict(list)
    for article in nonempty:
        by_content[article.content_sha256].append(article)
    canonical_by_hash = {
        fingerprint: min(group, key=lambda article: article.resource_id)
        for fingerprint, group in by_content.items()
    }
    duplicate_document_ids = {
        article.document_id
        for fingerprint, group in by_content.items()
        for article in group
        if article.document_id != canonical_by_hash[fingerprint].document_id
    }
    merged_products: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {}
    for fingerprint, group in by_content.items():
        canonical = canonical_by_hash[fingerprint]
        merged_products[canonical.document_id] = (
            tuple(sorted({value for article in group for value in article.product_ids})),
            tuple(sorted({value for article in group for value in article.product_numbers})),
            tuple(sorted({value for article in group for value in article.first_categories})),
        )

    active_hashes = set(by_content)
    competition_shadowed = 0
    competition_documents = list(
        db.scalars(select(Document).where(Document.kind == "competition_qa"))
    )
    for document in competition_documents:
        document.source_layer = COMPETITION_LAYER
        document.source_record_id = document.source_record_id or document.id
        document.knowledge_type = document.knowledge_type or "qa"
        document.content_sha256 = _competition_content_hash(db, document)
        if document.content_sha256 and document.content_sha256 in active_hashes:
            document.visibility = DUPLICATE_VISIBILITY
            competition_shadowed += 1
        else:
            document.visibility = PUBLIC_VISIBILITY

    chunks: list[Chunk] = []
    knowledge_types: Counter[str] = Counter()
    for article in sorted(articles, key=lambda value: value.resource_id):
        if not article.content:
            visibility = EMPTY_VISIBILITY
        elif article.document_id in duplicate_document_ids:
            visibility = DUPLICATE_VISIBILITY
        else:
            visibility = PUBLIC_VISIBILITY

        product_ids = article.product_ids
        product_numbers = article.product_numbers
        first_categories = article.first_categories
        if article.document_id in merged_products:
            product_ids, product_numbers, first_categories = merged_products[article.document_id]

        document = db.get(Document, article.document_id)
        if document is None:
            document = Document(id=article.document_id)
            db.add(document)
        document.title = article.title
        document.url = article.url
        document.kind = OFFICIAL_KIND
        document.source_layer = OFFICIAL_LAYER
        document.source_record_id = article.resource_id
        document.language = "en"
        document.sha256 = article.source_sha256
        document.content_sha256 = article.content_sha256
        document.knowledge_type = article.knowledge_type
        document.product_ids = list(product_ids)
        document.product_numbers = list(product_numbers)
        document.product_category = _product_category(first_categories)
        document.visibility = visibility
        document.source_row = None
        document.source_published_at = article.published_at
        document.source_fetched_at = article.fetched_at
        document.dataset_sha256 = dataset_sha

        db.query(Chunk).filter(Chunk.document_id == article.document_id).delete(
            synchronize_session=False
        )
        if article.content:
            knowledge_types[article.knowledge_type] += 1
            for page, content in enumerate(
                split_article(
                    article.title,
                    article.content,
                    max_chars=max_chars,
                    overlap_chars=overlap_chars,
                ),
                1,
            ):
                chunks.append(
                    Chunk(
                        id=f"{article.document_id}:{page:04d}",
                        document_id=article.document_id,
                        page=page,
                        content=content,
                    )
                )
    db.flush()
    db.add_all(chunks)
    db.flush()

    body_count = len(nonempty)
    official_duplicate_count = len(duplicate_document_ids)
    return {
        "import_contract_version": IMPORT_CONTRACT_VERSION,
        "dataset_sha256": dataset_sha,
        "source_files": checksums,
        "collected_at_utc": manifest.get("collected_at_utc"),
        "articles_seen": len(articles),
        "articles_imported": body_count,
        "articles_empty": len(articles) - body_count,
        "articles_searchable": body_count - official_duplicate_count,
        "chunks_created": len(chunks),
        "official_exact_duplicates_shadowed": official_duplicate_count,
        "competition_exact_duplicates_shadowed": competition_shadowed,
        "archived_source_versions": archived_versions,
        "product_links": sum(len(article.product_ids) for article in articles),
        "knowledge_types": dict(sorted(knowledge_types.items())),
        "mode": "official_public_knowledge_versioned",
    }
