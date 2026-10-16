"""Real lexical retrieval over ingested text; metadata-only links are never evidence."""

import hashlib
import math
import re
import unicodedata
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Chunk, Document, ErrorCode, Knowledge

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
RRF_K = 60
SUPPORT_THRESHOLD_BPS = 1200


def tokens(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value).lower()
    words = re.findall(r"[a-z0-9]+", value)
    for run in re.findall(r"[\u4e00-\u9fff]+", value):
        words.extend(run[i : i + 2] for i in range(max(1, len(run) - 1)))
    return words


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


def _hashing_vector(value: str, dimensions: int = 256) -> Counter:
    vector = Counter()
    for term in tokens(value):
        digest = hashlib.blake2b(term.encode(), digest_size=8).digest()
        feature = int.from_bytes(digest, "big") % dimensions
        vector[feature] += 1.0
    return vector


def _cosine(left: Counter, right: Counter) -> float:
    if not left or not right:
        return 0.0
    numerator = sum(value * right.get(key, 0.0) for key, value in left.items())
    denominator = math.sqrt(sum(value * value for value in left.values())) * math.sqrt(
        sum(value * value for value in right.values())
    )
    return numerator / denominator if denominator else 0.0


def retrieve_with_diagnostics(
    db: Session,
    query: str,
    limit: int = 5,
    product: str = "",
) -> dict:
    requested_products = product_numbers(product)
    rows = [
        {
            "id": c.id,
            "document_id": d.id,
            "title": d.title,
            "url": (
                f"{d.url}#row={c.page}" if d.kind == "competition_qa" else f"{d.url}#page={c.page}"
            ),
            "page": c.page,
            "content": c.content,
            "sha256": d.sha256,
            "product_numbers": d.product_numbers,
        }
        for c, d in db.execute(
            select(Chunk, Document).join(Document).where(Document.visibility == "public")
        )
        if not requested_products
        or (d.product_numbers and requested_products.intersection(d.product_numbers))
    ]
    for k in db.scalars(select(Knowledge).where(Knowledge.state == "published")):
        source = db.get(Document, k.source_ids[0])
        if (
            source
            and source.visibility == "public"
            and (
                not requested_products
                or (
                    source.product_numbers
                    and requested_products.intersection(source.product_numbers)
                )
            )
        ):
            rows.append(
                {
                    "id": k.id,
                    "document_id": source.id,
                    "title": k.title,
                    "url": source.url,
                    "page": None,
                    "content": f"适用条件：{k.conditions}\n{k.answer}",
                    "sha256": source.sha256,
                    "product_numbers": source.product_numbers,
                }
            )
    if not rows:
        return {
            "found": False,
            "sources": [],
            "retrieval_mode": RETRIEVAL_MODE,
            "vector_kind": VECTOR_KIND,
            "index_version": RETRIEVAL_INDEX_VERSION,
            "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
            "candidate_count": 0,
            "rejected_unsupported": 0,
        }
    terms = set(tokens(query))
    counts = [Counter(tokens(r["content"])) for r in rows]
    average = max(1.0, sum(sum(c.values()) for c in counts) / len(counts))
    frequencies = {t: sum(t in c for c in counts) for t in terms}
    bm25_scores = {}
    for row, count in zip(rows, counts, strict=True):
        score = 0.0
        for term in terms:
            tf = count[term]
            if tf:
                idf = math.log(
                    1 + (len(rows) - frequencies[term] + 0.5) / (frequencies[term] + 0.5)
                )
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * sum(count.values()) / average))
        if score > 0:
            bm25_scores[row["id"]] = score
    query_vector = _hashing_vector(query)
    vector_scores = {
        row["id"]: _cosine(query_vector, _hashing_vector(row["content"]))
        for row in rows
    }
    bm25_rank = {
        source_id: index
        for index, (source_id, _) in enumerate(
            sorted(bm25_scores.items(), key=lambda item: (-item[1], item[0])),
            start=1,
        )
    }
    vector_rank = {
        source_id: index
        for index, (source_id, score) in enumerate(
            sorted(vector_scores.items(), key=lambda item: (-item[1], item[0])),
            start=1,
        )
        if score > 0
    }
    by_id = {row["id"]: row for row in rows}
    candidates = set(bm25_rank) | set(vector_rank)
    scored = []
    for source_id in candidates:
        row = by_id[source_id]
        rrf_score = sum(
            1 / (RRF_K + rank)
            for rank in (bm25_rank.get(source_id), vector_rank.get(source_id))
            if rank is not None
        )
        row_terms = set(tokens(row["content"]))
        coverage = len(terms.intersection(row_terms)) / max(1, len(terms))
        cosine = vector_scores.get(source_id, 0.0)
        product_match = (
            not requested_products
            or not row["product_numbers"]
            or bool(requested_products.intersection(row["product_numbers"]))
        )
        support_bps = int(
            min(1.0, 0.65 * coverage + 0.35 * cosine) * 10000
        ) if product_match else 0
        rerank_score = rrf_score + 0.20 * coverage + 0.15 * cosine
        enriched = {
            **row,
            "confidence": round(support_bps / 10000, 4),
            "retrieval": {
                "mode": RETRIEVAL_MODE,
                "vector_kind": VECTOR_KIND,
                "index_version": RETRIEVAL_INDEX_VERSION,
                "bm25_score": round(bm25_scores.get(source_id, 0.0), 8),
                "vector_cosine": round(cosine, 8),
                "rrf_score": round(rrf_score, 8),
                "rerank_score": round(rerank_score, 8),
            },
            "support_bps": support_bps,
            "support_status": (
                "supported" if support_bps >= SUPPORT_THRESHOLD_BPS else "insufficient"
            ),
        }
        scored.append((rerank_score, source_id, enriched))
    ranked = [
        row
        for _, _, row in sorted(scored, key=lambda item: (-item[0], item[1]))
    ]
    supported = [
        row for row in ranked if row["support_bps"] >= SUPPORT_THRESHOLD_BPS
    ][:limit]
    return {
        "found": bool(supported),
        "sources": supported,
        "retrieval_mode": RETRIEVAL_MODE,
        "vector_kind": VECTOR_KIND,
        "index_version": RETRIEVAL_INDEX_VERSION,
        "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
        "candidate_count": len(ranked),
        "rejected_unsupported": len(ranked) - len(supported),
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
    return {
        "id": doc.id,
        "title": doc.title,
        "url": doc.url,
        "kind": doc.kind,
        "language": doc.language,
        "indexed": bool(indexed),
        "sha256": doc.sha256,
        "product_numbers": doc.product_numbers,
        "visibility": doc.visibility,
    }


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
