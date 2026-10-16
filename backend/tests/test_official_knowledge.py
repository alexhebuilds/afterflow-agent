import hashlib
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.db import Chunk, Document, SessionLocal
from app.knowledge import retrieve
from app.official_knowledge import (
    ARCHIVED_VISIBILITY,
    DUPLICATE_VISIBILITY,
    EMPTY_VISIBILITY,
    OFFICIAL_KIND,
    OFFICIAL_LAYER,
    PUBLIC_VISIBILITY,
    content_fingerprint,
    import_official_knowledge,
)


def article_record(
    resource_id,
    title,
    content,
    product_ids,
    *,
    source_sha=None,
):
    source_sha = source_sha or hashlib.sha256(resource_id.encode()).hexdigest()
    return {
        "schema_version": 2,
        "resource_id": resource_id,
        "fetched_at_utc": "2026-10-12T11:56:57+00:00",
        "source": {
            "requested_url": f"https://service.eufy.com/article-description/{resource_id}",
            "resolved_url": f"https://service.eufy.com/article-description/{resource_id}",
            "content_type": "text/html",
            "source_sha256": source_sha,
            "source_bytes": 1234,
            "next_build_id": "test-build",
        },
        "article": {
            "article_id": resource_id.removeprefix("article-"),
            "title": title,
            "content_html": f"<p>{content}</p>",
            "content_text": content,
            "last_published_at": "2026-09-29 09:43:51",
        },
        "knowledge_type": "troubleshooting",
        "knowledge_type_provenance": "source_metadata",
        "knowledge_type_evidence": "test",
        "product_ids": product_ids,
        "data_categories": [],
    }


def write_snapshot(folder, records, profiles=None):
    profiles = profiles or [
        {
            "product_id": "product-1",
            "product_name": "Robot One",
            "model_number": "T1000",
            "first_category": "RoboVac",
        },
        {
            "product_id": "product-2",
            "product_name": "Camera Two",
            "model_number": "T2000",
            "first_category": "Battery Camera",
        },
    ]
    articles_payload = "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        for record in records
    )
    profile_payload = json.dumps(profiles, ensure_ascii=False, sort_keys=True)
    manifest = {
        "schema_version": 2,
        "collected_at_utc": "2026-10-12T15:41:42+00:00",
        "counts": {
            "catalog_products": len(profiles),
            "article_pages": len(records),
            "article_bodies": sum(
                bool(record["article"]["content_text"].strip()) for record in records
            ),
            "empty_article_bodies": sum(
                not record["article"]["content_text"].strip() for record in records
            ),
        },
    }
    manifest_payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    payloads = {
        "articles.ndjson": articles_payload,
        "product_profiles.json": profile_payload,
        "manifest.json": manifest_payload,
    }
    for name, payload in payloads.items():
        (folder / name).write_text(payload, encoding="utf-8")
    checksums = [
        f"{hashlib.sha256(payload.encode()).hexdigest()}  {name}"
        for name, payload in sorted(payloads.items())
    ]
    (folder / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")


def test_imports_versions_chunks_and_deduplicates_layers(tmp_path):
    repeated = (
        "Place the device on a level surface. "
        "Hold the reset button for ten seconds before reconnecting power. "
    ) * 18
    records = [
        article_record(
            "article-001",
            "Shared reset procedure",
            repeated,
            ["product-1"],
        ),
        article_record(
            "article-002",
            "Shared reset procedure",
            repeated,
            ["product-2"],
        ),
        article_record(
            "article-003",
            "Reconnect after a failed update",
            "Disconnect power for one minute, then reconnect and retry the update.",
            ["product-1"],
        ),
        article_record(
            "article-004",
            "Empty source page",
            "",
            ["product-1"],
        ),
    ]
    write_snapshot(tmp_path, records)

    competition_title = records[2]["article"]["title"]
    competition_body = records[2]["article"]["content_text"]
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="competition-duplicate",
                title=competition_title,
                url="competition://fixture",
                kind="competition_qa",
                source_layer="competition",
                source_record_id="competition-duplicate",
                language="en",
                sha256="a" * 64,
                content_sha256=content_fingerprint(competition_title, competition_body),
                knowledge_type="qa",
                product_ids=[],
                product_numbers=["T1000"],
                product_category="robovac",
                visibility=PUBLIC_VISIBILITY,
                dataset_sha256="a" * 64,
            )
        )
        db.flush()
        db.add(
            Chunk(
                id="competition-duplicate:1",
                document_id="competition-duplicate",
                page=1,
                content=f"{competition_title}\n{competition_body}",
            )
        )

    with SessionLocal.begin() as db:
        report = import_official_knowledge(db, tmp_path, max_chars=800, overlap_chars=100)

    assert report["articles_seen"] == 4
    assert report["articles_imported"] == 3
    assert report["articles_empty"] == 1
    assert report["articles_searchable"] == 2
    assert report["official_exact_duplicates_shadowed"] == 1
    assert report["competition_exact_duplicates_shadowed"] == 1
    assert report["chunks_created"] >= 5
    assert len(report["dataset_sha256"]) == 64

    first_id = f"eufy:article-001:{records[0]['source']['source_sha256'][:16]}"
    duplicate_id = f"eufy:article-002:{records[1]['source']['source_sha256'][:16]}"
    empty_id = f"eufy:article-004:{records[3]['source']['source_sha256'][:16]}"
    with SessionLocal() as db:
        first = db.get(Document, first_id)
        assert first.kind == OFFICIAL_KIND
        assert first.source_layer == OFFICIAL_LAYER
        assert first.source_record_id == "article-001"
        assert first.visibility == PUBLIC_VISIBILITY
        assert first.product_ids == ["product-1", "product-2"]
        assert first.product_numbers == ["T1000", "T2000"]
        assert first.knowledge_type == "troubleshooting"
        assert first.source_published_at == datetime(2026, 9, 29, 9, 43, 51, tzinfo=UTC)
        assert db.get(Document, duplicate_id).visibility == DUPLICATE_VISIBILITY
        assert db.get(Document, empty_id).visibility == EMPTY_VISIBILITY
        assert db.get(Document, "competition-duplicate").visibility == DUPLICATE_VISIBILITY
        assert (
            db.scalar(
                select(func.count())
                .select_from(Chunk)
                .where(Chunk.document_id == duplicate_id)
            )
            > 0
        )

        camera_results = retrieve(
            db,
            "hold the reset button for ten seconds",
            product="T2000",
        )
        assert len({item["document_id"] for item in camera_results}) == len(camera_results)
        assert camera_results[0]["document_id"] == first_id
        assert camera_results[0]["source_layer"] == OFFICIAL_LAYER
        assert camera_results[0]["url"].startswith("https://service.eufy.com/")
        assert "#page=" not in camera_results[0]["url"]

        update_results = retrieve(db, "reconnect and retry the update", product="T1000")
        assert update_results[0]["document_id"].startswith("eufy:article-003:")
        assert all(item["document_id"] != "competition-duplicate" for item in update_results)

    old_first_id = first_id
    records[0]["source"]["source_sha256"] = "f" * 64
    write_snapshot(tmp_path, records)
    with SessionLocal.begin() as db:
        version_report = import_official_knowledge(db, tmp_path)
    new_first_id = "eufy:article-001:" + "f" * 16

    assert version_report["archived_source_versions"] == 1
    with SessionLocal() as db:
        assert db.get(Document, old_first_id).visibility == ARCHIVED_VISIBILITY
        assert db.get(Document, new_first_id).visibility == PUBLIC_VISIBILITY

    with SessionLocal.begin() as db:
        same_report = import_official_knowledge(db, tmp_path)
    assert same_report["chunks_created"] == version_report["chunks_created"]
    with SessionLocal() as db:
        current = db.scalar(
            select(func.count())
            .select_from(Document)
            .where(
                Document.source_layer == OFFICIAL_LAYER,
                Document.dataset_sha256 == same_report["dataset_sha256"],
            )
        )
        assert current == 4


def test_rejects_modified_official_snapshot(tmp_path):
    records = [
        article_record(
            "article-001",
            "Reset procedure",
            "Hold reset for ten seconds.",
            ["product-1"],
        )
    ]
    write_snapshot(tmp_path, records)
    with (tmp_path / "articles.ndjson").open("a", encoding="utf-8") as handle:
        handle.write("{}\n")

    with SessionLocal.begin() as db:
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            import_official_knowledge(db, tmp_path)


def test_rejects_unknown_product_relationship(tmp_path):
    records = [
        article_record(
            "article-001",
            "Reset procedure",
            "Hold reset for ten seconds.",
            ["missing-product"],
        )
    ]
    write_snapshot(tmp_path, records)

    with SessionLocal.begin() as db:
        with pytest.raises(ValueError, match="unknown products"):
            import_official_knowledge(db, tmp_path)
