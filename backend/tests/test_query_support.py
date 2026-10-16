from app.agent.schemas import IntentCandidate, Understanding
from app.db import (
    Document,
    QueryExample,
    QueryExampleProduct,
    SessionLocal,
)
from app.query_support import apply_query_support, retrieve_query_examples


def test_empty_query_support_has_stable_diagnostics():
    with SessionLocal() as db:
        result = retrieve_query_examples(
            db,
            "configure room cleaning",
            product_number="T2080",
        )
    assert result == {
        "found": False,
        "examples": [],
        "retrieval_mode": "bm25+local_feature_hashing+rrf+deterministic_rerank",
        "vector_kind": "local_feature_hashing_not_learned_embedding",
        "index_version": "query-examples.product-scoped.local-hybrid.v1",
        "support_threshold_bps": 1000,
        "candidate_count": 0,
        "rejected_unsupported": 0,
    }


def add_example(
    db,
    *,
    suffix: str,
    product_number: str,
    query_text: str,
    route_hint: str,
    active: bool = True,
) -> None:
    document_id = f"knowledge-{suffix}"
    example_id = f"query-example-{suffix}"
    db.add(
        Document(
            id=document_id,
            title=query_text,
            url=f"competition://fixture/{suffix}",
            kind="competition_qa",
            language="en",
            sha256="a" * 64,
            product_numbers=[product_number],
            visibility="public",
            source_row=2,
            dataset_sha256="a" * 64,
        )
    )
    db.flush()
    db.add(
        QueryExample(
            id=example_id,
            source_knowledge_id=document_id,
            query_text=query_text,
            domain="clean",
            route_hint=route_hint,
            hint_method="rule_v1",
            hint_version="query-route-test.v1",
            visibility="public",
            source_sha256="a" * 64,
            dataset_sha256="a" * 64,
            query_index_version="query-examples.test.v1",
            usage_scope="understanding_support",
            active=active,
            source_row=2,
        )
    )
    db.flush()
    db.add(
        QueryExampleProduct(
            query_example_id=example_id,
            product_number=product_number,
        )
    )


def test_query_examples_are_deterministic_and_product_scoped():
    with SessionLocal.begin() as db:
        add_example(
            db,
            suffix="robot",
            product_number="T2080",
            query_text="How do I configure room cleaning?",
            route_hint="usage",
        )
        add_example(
            db,
            suffix="pump",
            product_number="T8D04",
            query_text="How do I configure room cleaning?",
            route_hint="troubleshoot",
        )
        add_example(
            db,
            suffix="inactive",
            product_number="T2080",
            query_text="How do I configure room cleaning?",
            route_hint="troubleshoot",
            active=False,
        )

    with SessionLocal() as db:
        first = retrieve_query_examples(
            db,
            "configure room cleaning",
            product_number="T2080",
        )
        second = retrieve_query_examples(
            db,
            "configure room cleaning",
            product_number="T2080",
        )
        without_product = retrieve_query_examples(
            db,
            "configure room cleaning",
            product_number="",
        )
    assert first == second
    assert without_product["found"] is False
    assert without_product["examples"] == []
    assert first["found"] is True
    assert first["candidate_count"] == 1
    assert first["rejected_unsupported"] == 0
    examples = first["examples"]
    assert [item["query_example_id"] for item in examples] == ["query-example-robot"]
    assert examples[0]["product_numbers"] == ["T2080"]
    assert examples[0]["route_hint"] == "usage"
    assert examples[0]["confidence"] == examples[0]["support_bps"] / 10000
    assert examples[0]["score_kind"] == "rank_score"
    assert "action" not in examples[0]
    assert "answer" not in examples[0]


def test_query_support_only_replaces_unknown_with_action_none():
    examples = [
        {
            "query_example_id": "query-example-robot",
            "route_hint": "troubleshoot",
            "query_index_version": "query-examples.test.v1",
            "support_bps": 7000,
        }
    ]
    unknown = Understanding(intents=[IntentCandidate(intent="unknown")])
    enriched = apply_query_support(unknown, examples)
    assert [(item.intent, item.action) for item in enriched.intents] == [("troubleshoot", "none")]
    assert enriched.intents[0].score_kind == "rank_score"
    assert enriched.intents[0].key_fields == {
        "query_example_id": "query-example-robot",
        "query_index_version": "query-examples.test.v1",
    }

    strong = Understanding(intents=[IntentCandidate(intent="after_sales", action="refund")])
    unchanged = apply_query_support(strong, examples)
    assert unchanged == strong

    safety = Understanding(
        intents=[IntentCandidate(intent="unknown")],
        safety=True,
    )
    assert apply_query_support(safety, examples) == safety

    human = Understanding(
        intents=[IntentCandidate(intent="unknown")],
        human_requested=True,
    )
    assert apply_query_support(human, examples) == human


def test_other_query_hint_keeps_unknown():
    parsed = Understanding(intents=[IntentCandidate(intent="unknown")])
    result = apply_query_support(
        parsed,
        [
            {
                "query_example_id": "query-example-other",
                "route_hint": "other",
                "query_index_version": "query-examples.test.v1",
                "support_bps": 9000,
            },
            {
                "query_example_id": "query-example-lower",
                "route_hint": "troubleshoot",
                "query_index_version": "query-examples.test.v1",
                "support_bps": 8000,
            }
        ],
    )
    assert result == parsed
