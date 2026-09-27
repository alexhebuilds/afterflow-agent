"""Real lexical retrieval over ingested text; metadata-only links are never evidence."""

import math
import re
import unicodedata
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Chunk, Document, Knowledge


def tokens(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value).lower()
    words = re.findall(r"[a-z0-9]+", value)
    for run in re.findall(r"[\u4e00-\u9fff]+", value):
        words.extend(run[i : i + 2] for i in range(max(1, len(run) - 1)))
    return words


def retrieve(db: Session, query: str, limit: int = 5) -> list[dict]:
    rows = [
        {
            "id": c.id,
            "document_id": d.id,
            "title": d.title,
            "url": f"{d.url}#page={c.page}",
            "page": c.page,
            "content": c.content,
            "sha256": d.sha256,
        }
        for c, d in db.execute(select(Chunk, Document).join(Document))
    ]
    for k in db.scalars(select(Knowledge).where(Knowledge.state == "published")):
        source = db.get(Document, k.source_ids[0])
        if source:
            rows.append(
                {
                    "id": k.id,
                    "document_id": source.id,
                    "title": k.title,
                    "url": source.url,
                    "page": None,
                    "content": f"适用条件：{k.conditions}\n{k.answer}",
                    "sha256": source.sha256,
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
