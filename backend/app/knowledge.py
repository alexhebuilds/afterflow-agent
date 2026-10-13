"""Real lexical retrieval over ingested text; metadata-only links are never evidence."""

import math
import re
import unicodedata
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Chunk, Document, Knowledge

PRODUCT_ALIASES = (
    ("breast pump s1 pro", {"T8D04"}),
    ("x10 pro", {"T2351"}),
    ("omni e28", {"T2352"}),
    ("e28", {"T2352"}),
    ("omni e25", {"T2353"}),
    ("e25", {"T2353"}),
    ("omni c20", {"T2280"}),
    ("c20", {"T2280"}),
    ("s1 pro", {"T2080", "T8D04"}),
)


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
    for alias, numbers in PRODUCT_ALIASES:
        if alias in normalized:
            return numbers
    return set()


def retrieve(db: Session, query: str, limit: int = 5, product: str = "") -> list[dict]:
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
        or not d.product_numbers
        or requested_products.intersection(d.product_numbers)
    ]
    for k in db.scalars(select(Knowledge).where(Knowledge.state == "published")):
        source = db.get(Document, k.source_ids[0])
        if (
            source
            and source.visibility == "public"
            and (
                not requested_products
                or not source.product_numbers
                or requested_products.intersection(source.product_numbers)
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
        return []
    terms = set(tokens(query))
    counts = [Counter(tokens(r["content"])) for r in rows]
    average = sum(sum(c.values()) for c in counts) / len(counts)
    frequencies = {t: sum(t in c for c in counts) for t in terms}
    scored = []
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
            scored.append((score, row))
    return [row for _, row in sorted(scored, key=lambda x: x[0], reverse=True)[:limit]]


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
