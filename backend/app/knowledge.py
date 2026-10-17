"""Real lexical retrieval over ingested text; metadata-only links are never evidence."""

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog import CatalogUnavailable, enrich_resource_reference
from app.db import Chunk, Document, ErrorCode, Knowledge
from app.knowledge_release import (
    active_projection,
    document_hash,
    knowledge_hash,
)
from app.local_retrieval import rank_local_hybrid
from app.local_retrieval import tokens as tokens

PRODUCT_ALIASES = (
    ("breast pump s1 pro", {"T8D04"}),
    ("x10 pro", {"T2351"}),
    ("omni e28", {"T2352"}),
    ("e28", {"T2352"}),
    ("omni e25", {"T2353"}),
    ("e25", {"T2353"}),
    ("omni c20", {"T2280"}),
    ("c20", {"T2280"}),
    ("bottle washer s1 pro", {"T6010"}),
    ("洗瓶机 s1 pro", {"T6010"}),
)
RETRIEVAL_INDEX_VERSION = "published-content.local-hybrid.v1"
RETRIEVAL_MODE = "bm25+local_feature_hashing+rrf+deterministic_rerank"
VECTOR_KIND = "local_feature_hashing_not_learned_embedding"
SUPPORT_THRESHOLD_BPS = 1200
SOURCE_LAYER_PRIORITY = {
    "official": 0,
    "reviewed": 1,
    "legacy": 2,
    "competition": 3,
}


def detect_conflicts(candidates: list[dict]) -> tuple[list[dict], set[str]]:
    by_conflict_key: dict[str, list[dict]] = {}
    for row in candidates:
        conflict_key = row.get("_conflict_key")
        if not conflict_key and row.get("source_record_id"):
            conflict_key = f"source:{row['source_record_id']}"
        if conflict_key:
            by_conflict_key.setdefault(str(conflict_key), []).append(row)
    groups = []
    conflicting_ids: set[str] = set()
    for conflict_key, rows in sorted(by_conflict_key.items()):
        best_priority = min(
            SOURCE_LAYER_PRIORITY.get(str(item.get("source_layer") or ""), 99) for item in rows
        )
        authoritative = [
            item
            for item in rows
            if SOURCE_LAYER_PRIORITY.get(str(item.get("source_layer") or ""), 99) == best_priority
        ]
        hashes = {
            str(
                item.get("_source_hash")
                or item.get("content_sha256")
                or item.get("sha256")
                or ""
            )
            for item in authoritative
        }
        if len(authoritative) > 1 and len(hashes) > 1:
            ids = sorted(str(item["id"]) for item in authoritative)
            conflicting_ids.update(ids)
            groups.append(
                {
                    "conflict_key": conflict_key,
                    "source_ids": ids,
                    "source_layer": authoritative[0]["source_layer"],
                    "reason": "same_authority_different_content",
                }
            )
    return groups, conflicting_ids


def citation_url(document: Document, page: int | None) -> str:
    if document.kind == "competition_qa":
        return f"{document.url}#row={page}"
    if document.kind == "official_article":
        return document.url
    return f"{document.url}#page={page}"


def product_numbers(value: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    explicit = {part.upper() for part in re.findall(r"\bT[A-Z0-9]{3,7}\b", normalized.upper())}
    if explicit:
        return explicit
    if "s1 pro" in normalized and any(s in normalized for s in ("扫地", "robot", "robovac")):
        return {"T2080"}
    if "s1 pro" in normalized and any(s in normalized for s in ("吸奶", "breast", "pump")):
        return {"T8D04"}
    if "s1 pro" in normalized and any(s in normalized for s in ("洗瓶", "bottle washer")):
        return {"T6010"}
    for alias, numbers in PRODUCT_ALIASES:
        if alias in normalized:
            return numbers
    return set()


def retrieve_with_diagnostics(
    db: Session,
    query: str,
    limit: int = 5,
    product: str = "",
) -> dict:
    requested_products = product_numbers(product)
    projection = active_projection(db)
    rows = [
        {
            "id": c.id,
            "document_id": d.id,
            "title": d.title,
            "kind": d.kind,
            "source_layer": d.source_layer,
            "source_record_id": d.source_record_id,
            "knowledge_type": d.knowledge_type,
            "dataset_sha256": d.dataset_sha256,
            "language": d.language,
            "url": citation_url(d, c.page),
            "page": c.page,
            "content": c.content,
            "sha256": d.sha256,
            "content_sha256": d.content_sha256,
            "product_ids": d.product_ids,
            "product_numbers": d.product_numbers,
            "_dedupe_key": f"document:{d.id}",
            "_conflict_key": (f"source:{d.source_record_id}" if d.source_record_id else None),
            "_source_hash": document_hash(d),
        }
        for c, d in db.execute(
            select(Chunk, Document).join(Document).where(Document.visibility == "public")
        )
        if projection.allows("document", d.id, document_hash(d))
        if not requested_products
        or (d.product_numbers and requested_products.intersection(d.product_numbers))
    ]
    try:
        rows = [enrich_resource_reference(row) for row in rows]
    except CatalogUnavailable:
        pass
    for k in db.scalars(select(Knowledge).where(Knowledge.state == "published")):
        if not projection.allows("knowledge", k.id, knowledge_hash(k)):
            continue
        source = db.get(Document, k.source_ids[0])
        if (
            source
            and source.visibility == "public"
            and projection.allows("document", source.id, document_hash(source))
            and (
                not requested_products
                or (
                    source.product_numbers
                    and requested_products.intersection(source.product_numbers)
                )
            )
        ):
            row = {
                "id": k.id,
                "document_id": source.id,
                "title": k.title,
                "kind": source.kind,
                "source_layer": "reviewed",
                "source_record_id": source.source_record_id,
                "knowledge_type": source.knowledge_type,
                "dataset_sha256": source.dataset_sha256,
                "url": source.url,
                "language": source.language,
                "page": None,
                "content": f"适用条件：{k.conditions}\n{k.answer}",
                "sha256": source.sha256,
                "content_sha256": source.content_sha256,
                "product_ids": source.product_ids,
                "product_numbers": source.product_numbers,
                "_dedupe_key": f"knowledge:{k.id}",
                "_conflict_key": (
                    "knowledge:"
                    + unicodedata.normalize("NFKC", f"{k.title}|{k.conditions}").casefold().strip()
                ),
                "_source_hash": knowledge_hash(k),
            }
            try:
                row = enrich_resource_reference(row)
            except CatalogUnavailable:
                pass
            rows.append(row)
    if not rows:
        return {
            "found": False,
            "retrieval_status": "no_answer",
            "sources": [],
            "retrieval_mode": RETRIEVAL_MODE,
            "vector_kind": VECTOR_KIND,
            "index_version": projection.index_version,
            "manifest_sha256": projection.manifest_sha256,
            "index_released": projection.released,
            "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
            "candidate_count": 0,
            "rejected_unsupported": 0,
            "deduplicated_candidates": 0,
            "conflict_groups": [],
        }
    by_id = {row["id"]: row for row in rows}
    scored = []
    ranked_scores = rank_local_hybrid(query, rows)
    for score in ranked_scores:
        source_id = score["id"]
        row = by_id[source_id]
        coverage = score["coverage"]
        cosine = score["vector_cosine"]
        product_match = (
            not requested_products
            or not row["product_numbers"]
            or bool(requested_products.intersection(row["product_numbers"]))
        )
        support_bps = int(min(1.0, 0.65 * coverage + 0.35 * cosine) * 10000) if product_match else 0
        rerank_score = score["rerank_score"]
        enriched = {
            **row,
            "retrieval": {
                "mode": RETRIEVAL_MODE,
                "vector_kind": VECTOR_KIND,
                "index_version": projection.index_version,
                "bm25_score": round(score["bm25_score"], 8),
                "vector_cosine": round(cosine, 8),
                "rrf_score": round(score["rrf_score"], 8),
                "rerank_score": round(rerank_score, 8),
            },
            "support_bps": support_bps,
            "confidence": round(support_bps / 10000, 4),
            "score_kind": "rank_score",
            "support_status": (
                "supported" if support_bps >= SUPPORT_THRESHOLD_BPS else "insufficient"
            ),
        }
        layer_priority = SOURCE_LAYER_PRIORITY.get(row["source_layer"], 99)
        scored.append((rerank_score, layer_priority, source_id, enriched))
    ranked = [
        row
        for _, _, _, row in sorted(
            scored,
            key=lambda item: (-item[0], item[1], item[2]),
        )
    ]
    supported_before_deduplication = [
        row for row in ranked if row["support_bps"] >= SUPPORT_THRESHOLD_BPS
    ]
    supported_candidates = []
    seen_documents: set[str] = set()
    for row in supported_before_deduplication:
        dedupe_key = str(row["_dedupe_key"])
        if dedupe_key in seen_documents:
            continue
        seen_documents.add(dedupe_key)
        supported_candidates.append(row)
    conflict_groups, conflicting_ids = detect_conflicts(supported_candidates)
    if conflict_groups:
        conflict_sources = [
            {key: value for key, value in row.items() if not key.startswith("_")}
            for row in supported_candidates
            if str(row["id"]) in conflicting_ids
        ]
        return {
            "found": True,
            "retrieval_status": "conflict",
            "sources": conflict_sources,
            "retrieval_mode": RETRIEVAL_MODE,
            "vector_kind": VECTOR_KIND,
            "index_version": projection.index_version,
            "manifest_sha256": projection.manifest_sha256,
            "index_released": projection.released,
            "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
            "candidate_count": len(ranked),
            "rejected_unsupported": len(ranked) - len(supported_before_deduplication),
            "deduplicated_candidates": (
                len(supported_before_deduplication) - len(supported_candidates)
            ),
            "conflict_groups": conflict_groups,
        }
    supported = [
        {key: value for key, value in row.items() if not key.startswith("_")}
        for row in supported_candidates[:limit]
    ]
    return {
        "found": bool(supported),
        "retrieval_status": "answerable" if supported else "no_answer",
        "sources": supported,
        "retrieval_mode": RETRIEVAL_MODE,
        "vector_kind": VECTOR_KIND,
        "index_version": projection.index_version,
        "manifest_sha256": projection.manifest_sha256,
        "index_released": projection.released,
        "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
        "candidate_count": len(ranked),
        "rejected_unsupported": len(ranked) - len(supported_before_deduplication),
        "deduplicated_candidates": (
            len(supported_before_deduplication) - len(supported_candidates)
        ),
        "conflict_groups": [],
    }


def retrieve(db: Session, query: str, limit: int = 5, product: str = "") -> list[dict]:
    return retrieve_with_diagnostics(db, query, limit, product)["sources"]


def normalize_error_code(code: str) -> str:
    """归一化错误码：去空白、转大写，支撑精确匹配。"""
    return unicodedata.normalize("NFKC", code).replace(" ", "").upper()


def lookup_error_code(db: Session, code: str) -> dict | None:
    """按错误码精确查找释义与关联知识；未收录返回 None（不走向量兜底）。"""
    row = db.get(ErrorCode, normalize_error_code(code))
    if row is None:
        return None
    return {
        "code": row.code,
        "code_family": row.code_family,
        "meaning": row.meaning,
        "product_category": row.product_category,
        "product_numbers": row.product_numbers,
        "knowledge_ids": row.knowledge_ids,
        "source_rows": row.source_rows,
    }


def document_dto(db: Session, doc: Document) -> dict:
    indexed = db.scalar(select(Chunk.id).where(Chunk.document_id == doc.id).limit(1))
    result = {
        "id": doc.id,
        "title": doc.title,
        "url": doc.url,
        "kind": doc.kind,
        "source_layer": doc.source_layer,
        "source_record_id": doc.source_record_id,
        "language": doc.language,
        "indexed": bool(indexed),
        "sha256": doc.sha256,
        "content_sha256": doc.content_sha256,
        "dataset_sha256": doc.dataset_sha256,
        "knowledge_type": doc.knowledge_type,
        "product_ids": doc.product_ids,
        "product_numbers": doc.product_numbers,
        "visibility": doc.visibility,
        "source_published_at": (
            doc.source_published_at.isoformat() if doc.source_published_at else None
        ),
        "source_fetched_at": (doc.source_fetched_at.isoformat() if doc.source_fetched_at else None),
    }
    try:
        return enrich_resource_reference(result, doc.source_record_id)
    except CatalogUnavailable:
        return result


def checks(db: Session, item: Knowledge) -> dict:
    sources = [db.get(Document, key) for key in item.source_ids]
    source_ok = all(d and d.sha256 for d in sources)
    text = f"{item.title}\n{item.answer}\n{item.conditions}"
    privacy = not re.search(
        r"[\w.+-]+@[\w.-]+\.\w+|(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{17}[\dXx](?!\d)",
        text,
    )
    return {
        "sources_verified": source_ok,
        "privacy_pattern_check": privacy,
        "conditions_present": bool(item.conditions.strip()),
        "method": "来源 SHA / 常见个人信息格式 / 适用条件检查；不代表答案正确率评测",
        "passed": source_ok and privacy and bool(item.conditions.strip()),
    }
