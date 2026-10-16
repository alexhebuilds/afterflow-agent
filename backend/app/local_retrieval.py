"""Deterministic local hybrid ranking shared by answer and understanding retrieval."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from typing import Any

RRF_K = 60


def tokens(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value).lower()
    words = re.findall(r"[a-z0-9]+", value)
    for run in re.findall(r"[\u4e00-\u9fff]+", value):
        words.extend(run[i : i + 2] for i in range(max(1, len(run) - 1)))
    return words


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


def rank_local_hybrid(
    query: str,
    rows: list[dict[str, Any]],
    *,
    id_key: str = "id",
    text_key: str = "content",
) -> list[dict[str, Any]]:
    terms = set(tokens(query))
    if not terms or not rows:
        return []
    counts = [Counter(tokens(str(row[text_key]))) for row in rows]
    average = max(1.0, sum(sum(count.values()) for count in counts) / len(counts))
    frequencies = {term: sum(term in count for count in counts) for term in terms}
    bm25_scores = {}
    for row, count in zip(rows, counts, strict=True):
        score = 0.0
        for term in terms:
            frequency = count[term]
            if frequency:
                inverse_frequency = math.log(
                    1 + (len(rows) - frequencies[term] + 0.5) / (frequencies[term] + 0.5)
                )
                score += (
                    inverse_frequency
                    * frequency
                    * 2.2
                    / (frequency + 1.2 * (0.25 + 0.75 * sum(count.values()) / average))
                )
        if score > 0:
            bm25_scores[str(row[id_key])] = score
    query_vector = _hashing_vector(query)
    vector_scores = {
        str(row[id_key]): _cosine(
            query_vector,
            _hashing_vector(str(row[text_key])),
        )
        for row in rows
    }
    bm25_rank = {
        item_id: index
        for index, (item_id, _) in enumerate(
            sorted(bm25_scores.items(), key=lambda item: (-item[1], item[0])),
            start=1,
        )
    }
    vector_rank = {
        item_id: index
        for index, (item_id, score) in enumerate(
            sorted(vector_scores.items(), key=lambda item: (-item[1], item[0])),
            start=1,
        )
        if score > 0
    }
    by_id = {str(row[id_key]): row for row in rows}
    ranked = []
    for item_id in set(bm25_rank) | set(vector_rank):
        row = by_id[item_id]
        reciprocal_rank = sum(
            1 / (RRF_K + rank)
            for rank in (bm25_rank.get(item_id), vector_rank.get(item_id))
            if rank is not None
        )
        row_terms = set(tokens(str(row[text_key])))
        coverage = len(terms.intersection(row_terms)) / max(1, len(terms))
        cosine = vector_scores.get(item_id, 0.0)
        rerank_score = reciprocal_rank + 0.20 * coverage + 0.15 * cosine
        ranked.append(
            {
                "id": item_id,
                "bm25_score": bm25_scores.get(item_id, 0.0),
                "vector_cosine": cosine,
                "rrf_score": reciprocal_rank,
                "coverage": coverage,
                "rerank_score": rerank_score,
            }
        )
    return sorted(ranked, key=lambda item: (-item["rerank_score"], item["id"]))
