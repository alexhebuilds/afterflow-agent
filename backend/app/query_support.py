"""Product-scoped query examples that weakly support first-turn understanding."""

from __future__ import annotations

from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.schemas import IntentCandidate, Understanding
from app.db import QueryExample, QueryExampleProduct
from app.local_retrieval import rank_local_hybrid

QUERY_SUPPORT_MODE = "bm25+local_feature_hashing+rrf+deterministic_rerank"
QUERY_SUPPORT_VECTOR_KIND = "local_feature_hashing_not_learned_embedding"
QUERY_SUPPORT_INDEX_VERSION = "query-examples.product-scoped.local-hybrid.v1"
QUERY_SUPPORT_THRESHOLD_BPS = 1000


class QuerySupportResult(TypedDict):
    found: bool
    examples: list[dict]
    retrieval_mode: str
    vector_kind: str
    index_version: str
    support_threshold_bps: int
    candidate_count: int
    rejected_unsupported: int


def empty_query_support_result() -> QuerySupportResult:
    return {
        "found": False,
        "examples": [],
        "retrieval_mode": QUERY_SUPPORT_MODE,
        "vector_kind": QUERY_SUPPORT_VECTOR_KIND,
        "index_version": QUERY_SUPPORT_INDEX_VERSION,
        "support_threshold_bps": QUERY_SUPPORT_THRESHOLD_BPS,
        "candidate_count": 0,
        "rejected_unsupported": 0,
    }


def retrieve_query_examples(
    db: Session,
    query: str,
    *,
    product_number: str,
    limit: int = 5,
) -> QuerySupportResult:
    product_number = product_number.strip().upper()
    if not product_number or limit <= 0:
        return empty_query_support_result()
    examples = list(
        db.scalars(
            select(QueryExample)
            .join(
                QueryExampleProduct,
                QueryExampleProduct.query_example_id == QueryExample.id,
            )
            .where(
                QueryExampleProduct.product_number == product_number,
                QueryExample.active.is_(True),
                QueryExample.visibility == "public",
                QueryExample.usage_scope == "understanding_support",
            )
        )
    )
    rows = []
    by_id = {}
    for item in examples:
        row = {
            "id": item.id,
            "content": item.query_text,
        }
        rows.append(row)
        by_id[item.id] = item
    ranked = rank_local_hybrid(query, rows)
    supported_matches = []
    rejected_unsupported = 0
    for score in ranked:
        support_bps = int(
            min(
                1.0,
                0.65 * score["coverage"] + 0.35 * score["vector_cosine"],
            )
            * 10000
        )
        if support_bps < QUERY_SUPPORT_THRESHOLD_BPS:
            rejected_unsupported += 1
            continue
        item = by_id[score["id"]]
        supported_matches.append(
            {
                "query_example_id": item.id,
                "source_knowledge_id": item.source_knowledge_id,
                "query_text": item.query_text,
                "domain": item.domain,
                "product_numbers": [product_number],
                "route_hint": item.route_hint,
                "hint_method": item.hint_method,
                "hint_version": item.hint_version,
                "query_index_version": item.query_index_version,
                "usage_scope": item.usage_scope,
                "support_bps": support_bps,
                "confidence": support_bps / 10000,
                "score_kind": "rank_score",
                "retrieval": {
                    "mode": QUERY_SUPPORT_MODE,
                    "vector_kind": QUERY_SUPPORT_VECTOR_KIND,
                    "bm25_score": round(score["bm25_score"], 8),
                    "vector_cosine": round(score["vector_cosine"], 8),
                    "rrf_score": round(score["rrf_score"], 8),
                    "rerank_score": round(score["rerank_score"], 8),
                },
            }
        )
    matches = supported_matches[:limit]
    return {
        "found": bool(matches),
        "examples": matches,
        "retrieval_mode": QUERY_SUPPORT_MODE,
        "vector_kind": QUERY_SUPPORT_VECTOR_KIND,
        "index_version": QUERY_SUPPORT_INDEX_VERSION,
        "support_threshold_bps": QUERY_SUPPORT_THRESHOLD_BPS,
        "candidate_count": len(ranked),
        "rejected_unsupported": rejected_unsupported,
    }


def apply_query_support(
    parsed: Understanding,
    examples: list[dict],
) -> Understanding:
    if (
        parsed.safety
        or parsed.human_requested
        or any(candidate.intent != "unknown" for candidate in parsed.intents)
    ):
        return parsed
    supported = examples[0] if examples else None
    if (
        supported is None
        or supported["route_hint"] not in {"usage", "troubleshoot"}
        or supported["support_bps"] < QUERY_SUPPORT_THRESHOLD_BPS
    ):
        return parsed
    route_hint = supported["route_hint"]
    return parsed.model_copy(
        update={
            "dialogue_act": "issue",
            "intents": [
                IntentCandidate(
                    intent=route_hint,
                    action="none",
                    route_key=f"query_support_{route_hint}",
                    confidence_bps=min(7900, max(1000, supported["support_bps"])),
                    score_kind="rank_score",
                    priority=20,
                    key_fields={
                        "query_example_id": supported["query_example_id"],
                        "query_index_version": supported["query_index_version"],
                    },
                )
            ],
        }
    )
