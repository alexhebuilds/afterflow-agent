import hashlib
import json

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_api import identify, post

from app.competition import import_dataset, normalize_dealer_name
from app.db import (
    AuthorizedDealer,
    Chunk,
    Document,
    QueryExample,
    QueryExampleProduct,
    SandboxOrder,
    SandboxOrderLine,
    SessionLocal,
)
from app.knowledge import retrieve, retrieve_with_diagnostics
from app.main import app
from app.official_knowledge import content_fingerprint


def test_normalize_dealer_name_preserves_unicode_letters() -> None:
    assert (
        normalize_dealer_name("شركة حلول نون للتسويق الإلكتروني")
        == "شركة حلول نون للتسويق الإلكتروني"
    )
    assert normalize_dealer_name("Media Markt TV-HiFi-Elektro") == "media markt tv hifi elektro"


def write_dataset(folder):
    source_sha = "a" * 64
    assets = {
        "tickets.jsonl": [],
        "orders.jsonl": [
            {
                "order_ref": "Anker001",
                "source_rows": [2, 3],
                "shipping_address": "Virtual address",
                "data_classification": "synthetic_business_fixture",
                "line_items": [
                    {
                        "line_id": "Anker001-r2",
                        "source_row": 2,
                        "source_number": "1",
                        "sku": "T2080",
                        "product_description": "Robot",
                        "quantity": "1",
                        "purchase_date": "2026-01-01",
                        "warranty_end_date": "2027-01-01",
                        "order_status": "shipped",
                        "carrier": "carrier",
                        "tracking_number": "tracking-1",
                        "tracking_status": "delivered",
                        "shipped_at": "2026-01-02",
                        "amount": "100",
                    },
                    {
                        "line_id": "Anker001-r3",
                        "source_row": 3,
                        "source_number": "2",
                        "sku": "KIT-1",
                        "product_description": "Kit",
                        "quantity": "1",
                        "purchase_date": None,
                        "warranty_end_date": "2027-01-01",
                        "order_status": "shipped",
                        "carrier": None,
                        "tracking_number": None,
                        "tracking_status": None,
                        "shipped_at": "2026-01-03",
                        "amount": "20",
                    },
                ],
            }
        ],
        "knowledge.jsonl": [
            {
                "knowledge_id": "knowledge-visible",
                "source_sheet": "eufy Robovacs Q&A",
                "source_row": 2,
                "domain": "clean",
                "category_path": ["Clean", "Robot", "S1 Pro"],
                "title": "Visible filter guidance",
                "content": "Wait until the filter is fully dry.",
                "product_numbers": ["T2080"],
                "runtime_eligible": True,
            },
            {
                "knowledge_id": "knowledge-invisible",
                "source_sheet": "eufy Breast Pump Q&A",
                "source_row": 2,
                "domain": "mom_baby",
                "category_path": ["Mom & Baby", "Pump", "S1 Pro"],
                "title": "Invisible internal guidance",
                "content": "Internal content must not be indexed.",
                "product_numbers": ["T8D04"],
                "runtime_eligible": False,
            },
        ],
        "query_examples.jsonl": [
            {
                "query_example_id": "query-example-visible",
                "source_knowledge_id": "knowledge-visible",
                "source_sheet": "eufy Robovacs Q&A",
                "source_row": 2,
                "query_text": "Visible filter guidance",
                "domain": "clean",
                "category_path": ["Clean", "Robot", "S1 Pro"],
                "product_numbers": ["T2080"],
                "route_hint": "usage",
                "hint_method": "rule_v1",
                "hint_version": "query-route-test.v1",
                "visibility": "public",
                "source_sha256": source_sha,
                "dataset_sha256": source_sha,
                "query_index_version": "query-examples.test.v1",
                "usage_scope": "understanding_support",
                "active": True,
            }
        ],
        "dealers.jsonl": [
            {
                "dealer_id": "dealer-us-best-buy",
                "country": "US",
                "canonical_name": "Best Buy",
                "casefold_name": "best buy",
                "normalized_name": "best buy",
                "aliases": [],
                "source_rows": [2],
                "match_policy": "country_exact_then_casefold_name",
            }
        ],
    }
    files = []
    for name, records in assets.items():
        path = folder / name
        payload = "".join(
            json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n" for record in records
        )
        path.write_text(payload, encoding="utf-8")
        files.append(
            {
                "path": name,
                "records": len(records),
                "bytes": len(payload.encode()),
                "sha256": hashlib.sha256(payload.encode()).hexdigest(),
            }
        )
    manifest = {
        "schema_version": 2,
        "source": {"sha256": source_sha},
        "counts": {
            "orders": 1,
            "order_lines": 2,
            "knowledge": 2,
            "runtime_knowledge": 1,
            "query_examples": 1,
            "dealers": 1,
        },
        "understanding_support": {
            "hint_method": "rule_v1",
            "hint_version": "query-route-test.v1",
            "query_index_version": "query-examples.test.v1",
            "usage_scope": "understanding_support",
            "source_records": 2,
            "visible_source_records": 1,
            "derived_records": 1,
        },
        "files": files,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_import_and_read_only_integration_boundaries(client, tmp_path, monkeypatch):
    write_dataset(tmp_path)
    with SessionLocal.begin() as db:
        report = import_dataset(db, tmp_path)
    assert report == {
        "source_sha256": "a" * 64,
        "orders": 1,
        "order_lines": 2,
        "dealers": 1,
        "knowledge_indexed": 1,
        "knowledge_excluded": 1,
        "knowledge_duplicate_shadowed": 0,
        "query_examples_indexed": 1,
        "query_index_version": "query-examples.test.v1",
        "error_codes_indexed": 0,
        "tickets_imported": 0,
        "attachments_imported": 0,
        "mode": "read_only_competition_sandbox",
    }

    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SandboxOrder)) == 1
        assert db.scalar(select(func.count()).select_from(SandboxOrderLine)) == 2
        assert db.scalar(select(func.count()).select_from(AuthorizedDealer)) == 1
        assert db.scalar(select(func.count()).select_from(Document)) == 1
        assert db.scalar(select(func.count()).select_from(Chunk)) == 1
        assert db.scalar(select(func.count()).select_from(QueryExample)) == 1
        assert db.scalar(select(func.count()).select_from(QueryExampleProduct)) == 1
        assert db.get(Document, "knowledge-invisible") is None
        example = db.get(QueryExample, "query-example-visible")
        assert example.source_knowledge_id == "knowledge-visible"
        assert example.route_hint == "usage"
        passages = retrieve(db, "filter fully dry", product="eufy S1 Pro T2080")
        assert passages[0]["id"] == "knowledge-visible:1"
        diagnostics = retrieve_with_diagnostics(
            db,
            "filter fully dry",
            product="eufy S1 Pro T2080",
        )
        assert diagnostics["found"] is True
        assert diagnostics["retrieval_mode"].startswith("bm25+local_feature_hashing")
        assert diagnostics["vector_kind"] == "local_feature_hashing_not_learned_embedding"
        assert diagnostics["sources"][0]["support_status"] == "supported"
        assert diagnostics["sources"][0]["confidence"] == (
            diagnostics["sources"][0]["support_bps"] / 10000
        )
        assert diagnostics["sources"][0]["score_kind"] == "rank_score"
        assert diagnostics["sources"][0]["retrieval"]["rrf_score"] > 0
        assert diagnostics["sources"][0]["retrieval"]["rerank_score"] > 0
        monkeypatch.setattr("app.knowledge.SUPPORT_THRESHOLD_BPS", 10000)
        unsupported = retrieve_with_diagnostics(
            db,
            "filter",
            product="eufy S1 Pro T2080",
        )
        assert unsupported["found"] is False
        assert unsupported["sources"] == []
        assert unsupported["candidate_count"] > 0
        assert unsupported["rejected_unsupported"] > 0
        assert retrieve(db, "filter fully dry", product="Breast Pump S1 Pro T8D04") == []

    identify(client, "buyer")
    assert client.get("/api/integrations/orders?order_ref=Anker001").status_code == 403
    service = post(
        client,
        "/api/services",
        {
            "content": "The S1 Pro breast pump will not reconnect",
            "product_id": "a08J1000000Y0BHIA0",
        },
    )
    assert service.status_code == 201
    assert service.json()["product"] == "Wearable Breast Pump S1 Pro · T8D04"

    staff = TestClient(app)
    identify(staff, "seller")
    health = staff.get("/api/health").json()
    assert health["capabilities"]["orders"] is True
    assert health["capabilities"]["orders_mode"] == "sandbox"

    response = staff.get("/api/integrations/orders?order_ref=Anker001")
    assert response.status_code == 200
    result = response.json()
    assert result["mode"] == "sandbox"
    assert result["order"]["shipping_address"] == "Virtual address"
    assert len(result["order"]["line_items"]) == 2
    assert result["can_execute_business_action"] is False

    exact = staff.get(
        "/api/integrations/dealers",
        params={"country": "us", "seller_name": "best buy"},
    ).json()
    assert exact["status"] == "authorized"
    candidate = staff.get(
        "/api/integrations/dealers",
        params={"country": "US", "seller_name": "Best Bu"},
    ).json()
    assert candidate["status"] == "ambiguous"
    assert candidate["dealer"] is None


def test_import_is_idempotent_for_query_examples(tmp_path):
    write_dataset(tmp_path)
    with SessionLocal.begin() as db:
        first = import_dataset(db, tmp_path)
        second = import_dataset(db, tmp_path)
    assert first == second
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(QueryExample)) == 1
        assert db.scalar(select(func.count()).select_from(QueryExampleProduct)) == 1


def test_import_shadows_answer_duplicate_but_keeps_understanding_example(tmp_path):
    write_dataset(tmp_path)
    title = "Visible filter guidance"
    content = "Wait until the filter is fully dry."
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="official-filter-guidance",
                title=title,
                url="https://service.eufy.com/article-description/filter-guidance",
                kind="official_article",
                source_layer="official",
                source_record_id="article-filter-guidance",
                language="en",
                sha256="b" * 64,
                content_sha256=content_fingerprint(title, content),
                knowledge_type="maintenance",
                product_ids=["product-t2080"],
                product_numbers=["T2080"],
                product_category="robovac",
                visibility="public",
                dataset_sha256="c" * 64,
            )
        )
        db.flush()
        db.add(
            Chunk(
                id="official-filter-guidance:1",
                document_id="official-filter-guidance",
                page=1,
                content=f"{title}\n{content}",
            )
        )
        report = import_dataset(db, tmp_path)

    assert report["knowledge_duplicate_shadowed"] == 1
    with SessionLocal() as db:
        competition = db.get(Document, "knowledge-visible")
        assert competition.visibility == "duplicate_shadow"
        assert db.get(QueryExample, "query-example-visible") is not None
        passages = retrieve(db, "filter fully dry", product="T2080")
        assert passages[0]["document_id"] == "official-filter-guidance"
        assert all(item["document_id"] != "knowledge-visible" for item in passages)


def test_import_rejects_query_example_for_invisible_source(tmp_path):
    write_dataset(tmp_path)
    query_path = tmp_path / "query_examples.jsonl"
    item = json.loads(query_path.read_text(encoding="utf-8"))
    item["source_knowledge_id"] = "knowledge-invisible"
    payload = json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
    query_path.write_text(payload, encoding="utf-8")
    manifest_path = tmp_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = next(row for row in manifest["files"] if row["path"] == "query_examples.jsonl")
    entry["bytes"] = len(payload.encode())
    entry["sha256"] = hashlib.sha256(payload.encode()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with SessionLocal.begin() as db:
        try:
            import_dataset(db, tmp_path)
        except ValueError as exc:
            assert "runtime-visible" in str(exc)
        else:
            raise AssertionError("Invisible query-example source was accepted")


def test_import_rejects_modified_normalized_asset(tmp_path):
    write_dataset(tmp_path)
    with (tmp_path / "dealers.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("{}\n")
    with SessionLocal.begin() as db:
        try:
            import_dataset(db, tmp_path)
        except ValueError as exc:
            assert "SHA-256 mismatch" in str(exc)
        else:
            raise AssertionError("Modified normalized asset was accepted")
