from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.agent.domain import put_fact
from app.agent.question_ranking import (
    collect_question_candidates,
    question_ranking_audit,
    rank_question_candidates,
)
from app.agent.schemas import KnowledgeResult
from app.agent.tools import _hybrid_retrieve
from app.db import (
    Chunk,
    Document,
    Evidence,
    Knowledge,
    KnowledgeIndexManifest,
    KnowledgeIndexPointer,
    Service,
    SessionLocal,
)
from app.knowledge import retrieve_with_diagnostics
from app.knowledge_release import (
    active_projection,
    build_and_activate_manifest,
    rollback_manifest,
)


def add_document(
    db,
    document_id: str,
    content: str,
    *,
    visibility: str = "public",
    source_layer: str = "official",
    source_record_id: str | None = None,
    content_sha256: str | None = None,
) -> Document:
    digest = content_sha256 or (document_id[0] * 64)
    document = Document(
        id=document_id,
        title=f"Title {document_id}",
        url=f"https://example.test/{document_id}",
        kind="official_article",
        source_layer=source_layer,
        source_record_id=source_record_id,
        language="en",
        sha256=digest,
        content_sha256=digest,
        visibility=visibility,
    )
    db.add(document)
    db.flush()
    db.add(
        Chunk(
            id=f"{document_id}:1",
            document_id=document_id,
            page=1,
            content=content,
        )
    )
    return document


def release(db, reason: str = "m2-test") -> KnowledgeIndexManifest:
    return build_and_activate_manifest(
        db,
        actor="test:reviewer",
        reason=reason,
        evaluation_report_id="evaluation:m2-test",
    )


def test_manifest_excludes_unreleased_candidate_and_content_drift():
    with SessionLocal.begin() as db:
        released = add_document(
            db,
            "a-released",
            "battery charging indicator flashes reset dock",
        )
        add_document(
            db,
            "b-candidate",
            "battery charging indicator flashes candidate answer",
            visibility="candidate",
        )
        db.add(
            Knowledge(
                id="draft-knowledge",
                title="Battery reset",
                answer="Candidate-only answer",
                source_ids=[released.id],
                conditions="T2080",
                state="draft",
            )
        )
        manifest = release(db)
        assert manifest.document_ids == ["a-released"]
        assert manifest.knowledge_ids == []

        add_document(
            db,
            "c-after-release",
            "battery charging indicator flashes leaked answer",
        )

    with SessionLocal() as db:
        result = retrieve_with_diagnostics(db, "battery charging indicator flashes")
        assert result["retrieval_status"] == "answerable"
        assert [source["document_id"] for source in result["sources"]] == ["a-released"]
        assert result["index_released"] is True

    with SessionLocal.begin() as db:
        db.get(Document, "a-released").content_sha256 = "f" * 64

    with SessionLocal() as db:
        result = retrieve_with_diagnostics(db, "battery charging indicator flashes")
        assert result["retrieval_status"] == "no_answer"
        assert result["sources"] == []


def test_same_authority_conflict_is_retained_and_lower_authority_is_resolved():
    query = "charging light flashes while docked"
    with SessionLocal.begin() as db:
        add_document(
            db,
            "a-official",
            f"{query}; replace the charging base.",
            source_record_id="article-42",
            content_sha256="a" * 64,
        )
        add_document(
            db,
            "b-official",
            f"{query}; keep using the charging base.",
            source_record_id="article-42",
            content_sha256="b" * 64,
        )
        release(db, "conflicting official records")

    with SessionLocal() as db:
        result = retrieve_with_diagnostics(db, query)
        assert result["retrieval_status"] == "conflict"
        assert result["found"] is True
        assert {source["document_id"] for source in result["sources"]} == {
            "a-official",
            "b-official",
        }
        assert result["conflict_groups"][0]["reason"] == "same_authority_different_content"

    with SessionLocal.begin() as db:
        db.get(Document, "b-official").source_layer = "competition"
        release(db, "official precedence")

    with SessionLocal() as db:
        result = retrieve_with_diagnostics(db, query)
        assert result["retrieval_status"] == "answerable"
        assert result["conflict_groups"] == []


def test_manifests_are_immutable_and_pointer_release_rollback_is_atomic():
    with SessionLocal.begin() as db:
        add_document(db, "a-v1", "dock reset version one")
        first = release(db, "v1")
        first_id = first.id

    with pytest.raises(DBAPIError, match="knowledge index manifests are immutable"):
        with SessionLocal.begin() as db:
            db.execute(
                text(
                    "UPDATE knowledge_index_manifests "
                    "SET created_by = 'mutator' WHERE id = :manifest_id"
                ),
                {"manifest_id": first_id},
            )

    with SessionLocal.begin() as db:
        add_document(db, "b-v2", "dock reset version two")
        second = release(db, "v2")
        second_id = second.id
        pointer = db.get(KnowledgeIndexPointer, "answer_generation")
        assert pointer.manifest_id == second_id
        assert pointer.previous_manifest_id == first_id
        assert pointer.version == 2

    with SessionLocal.begin() as db:
        rollback_manifest(db, manifest_id=first_id, actor="test:rollback")
        pointer = db.get(KnowledgeIndexPointer, "answer_generation")
        assert pointer.manifest_id == first_id
        assert pointer.previous_manifest_id == second_id
        assert pointer.version == 3

    with SessionLocal() as db:
        projection = active_projection(db)
        assert projection.document_ids == frozenset({"a-v1"})
        assert projection.released is True
        old_manifest = db.scalar(
            select(KnowledgeIndexManifest).where(KnowledgeIndexManifest.id == second_id)
        )
        assert old_manifest


def test_semantic_only_conflict_is_rejected_after_hybrid_merge(monkeypatch):
    with SessionLocal.begin() as db:
        add_document(
            db,
            "a-semantic",
            "unrelated lexical content one",
            source_record_id="semantic-record",
            content_sha256="a" * 64,
        )
        add_document(
            db,
            "b-semantic",
            "unrelated lexical content two",
            source_record_id="semantic-record",
            content_sha256="b" * 64,
        )
        release(db, "semantic conflict")

    monkeypatch.setattr(
        "app.agent.tools.vector_store.query",
        lambda *_args, **_kwargs: [
            {
                "id": "a-semantic:1",
                "document_id": "a-semantic",
                "title": "A",
                "kind": "official_article",
                "source_layer": "official",
                "source_record_id": "semantic-record",
                "url": "https://example.test/a",
                "page": 1,
                "content": "semantic answer one",
                "sha256": "a" * 64,
                "content_sha256": "a" * 64,
                "product_ids": [],
                "product_numbers": [],
                "score": 0.91,
            },
            {
                "id": "b-semantic:1",
                "document_id": "b-semantic",
                "title": "B",
                "kind": "official_article",
                "source_layer": "official",
                "source_record_id": "semantic-record",
                "url": "https://example.test/b",
                "page": 1,
                "content": "semantic answer two",
                "sha256": "b" * 64,
                "content_sha256": "b" * 64,
                "product_ids": [],
                "product_numbers": [],
                "score": 0.90,
            },
        ],
    )
    with SessionLocal() as db:
        result = _hybrid_retrieve(db, "query absent from lexical documents")
    assert result["retrieval_status"] == "conflict"
    assert {source["id"] for source in result["sources"]} == {
        "a-semantic:1",
        "b-semantic:1",
    }
    assert result["conflict_groups"][0]["reason"] == "same_authority_different_content"


def test_knowledge_result_enforces_retrieval_tristate_contract():
    supported = KnowledgeResult(
        status="supported",
        retrieval_status="answerable",
        found=True,
        product="T2080",
        sources=[{"id": "source-1"}],
    )
    assert supported.retrieval_status == "answerable"

    resource_only = KnowledgeResult(
        status="no_answer",
        retrieval_status="no_answer",
        found=False,
        product="T2080",
        resources=[{"id": "video-1", "kind": "video"}],
    )
    assert resource_only.resources
    assert resource_only.found is False

    conflict = KnowledgeResult(
        status="conflict",
        retrieval_status="conflict",
        found=True,
        product="T2080",
        sources=[{"id": "source-1"}, {"id": "source-2"}],
        conflict_groups=[{"source_ids": ["source-1", "source-2"]}],
    )
    assert conflict.status == "conflict"

    with pytest.raises(ValidationError, match="answerable knowledge result"):
        KnowledgeResult(
            status="no_answer",
            retrieval_status="answerable",
            found=False,
            product="T2080",
        )
    with pytest.raises(ValidationError, match="retained conflict sources"):
        KnowledgeResult(
            status="conflict",
            retrieval_status="conflict",
            found=True,
            product="T2080",
        )


def test_evidence_status_and_source_locator_are_enforced():
    with SessionLocal.begin() as db:
        service = Service(owner="buyer-1", title="Evidence test")
        db.add(service)
        db.flush()
        evidence = put_fact(
            db,
            service,
            "error_code",
            "E23",
            "message-1",
            status="confirmed",
            source_locator={"message_id": "message-1", "span": [0, 3]},
            task_ids=["task-2", "task-1"],
            hypothesis_ids=["hypothesis-1"],
            score_kind="rank_score",
        )
        source = evidence.sources[-1]
        assert source["locator"] == {"message_id": "message-1", "span": [0, 3]}
        assert source["task_ids"] == ["task-1", "task-2"]
        assert source["hypothesis_ids"] == ["hypothesis-1"]
        assert source["score_kind"] == "rank_score"

    with SessionLocal.begin() as db:
        service = db.scalar(select(Service))
        with pytest.raises(ValueError, match="unsupported evidence status"):
            put_fact(db, service, "bad", "value", "message-2", status="guessed")

    with pytest.raises(IntegrityError):
        with SessionLocal.begin() as db:
            service = db.scalar(select(Service))
            db.add(
                Evidence(
                    session_id=service.id,
                    field="invalid_status",
                    status="guessed",
                )
            )
            db.flush()


def test_question_ranking_covers_dependencies_conflicts_and_repeat_exhaustion():
    tasks = [
        SimpleNamespace(
            id="task-after-sales",
            kind="after_sales",
            state={
                "missing_fields": ["order_ref", "fault_evidence"],
                "diagnostic_hypotheses": [
                    {
                        "hypothesis_id": "hypothesis-battery",
                        "unverified_conditions": ["charging light state"],
                    }
                ],
            },
        ),
        SimpleNamespace(
            id="task-troubleshoot",
            kind="troubleshoot",
            state={"missing_fields": ["order_ref"]},
        ),
    ]
    evidence = {
        "visual_product_conflict": SimpleNamespace(status="conflict"),
        "visual_clarification": SimpleNamespace(status="inferred"),
    }
    candidates = collect_question_candidates(
        tasks=tasks,
        evidence=evidence,
        understanding={"missing_info": ["error code"]},
    )
    ranked = rank_question_candidates(candidates)
    assert ranked[0].field == "product"
    assert ranked[0].expected_effect == "resolve_conflict"
    assert {item.field for item in ranked} >= {
        "product",
        "order_ref",
        "fault_evidence",
        "diagnosis",
        "error_code",
    }
    order = next(item for item in ranked if item.field == "order_ref")
    assert order.target_task_ids == ["task-after-sales", "task-troubleshoot"]
    audit = question_ranking_audit(ranked)
    assert audit["selected_question_id"] == ranked[0].question_id
    assert audit["strategy"] == "question-utility-heuristic.v1"

    exhausted = rank_question_candidates(
        candidates,
        question_counts={item.field: 2 for item in candidates},
        per_gap_limit=2,
    )
    assert exhausted == []
