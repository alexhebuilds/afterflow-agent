import asyncio
import hashlib
import io
import json
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select
from test_api import identify

from app.agent.parts import assess_part_evidence
from app.agent.provider import ProviderError
from app.agent.schemas import (
    MaterialAnalysis,
    MaterialIntake,
    ProductCategoryCandidate,
    VisualEvidence,
    VisualProductCandidate,
    VisualRegion,
)
from app.agent.sop_seed import load_competition_sop_manifest, seed_competition_sops
from app.config import get_settings
from app.db import Document, Evidence, Job, Service, SessionLocal, User
from app.media import VisualInput, ffmpeg_executable, prepare_visual_inputs
from app.model import run_one
from app.product_identify import (
    IdentifyCandidate,
    ProductCategoryIdentification,
    ProductIdentification,
    _merged_candidates,
    identify_products,
)
from app.visual_catalog import retrieve_visual_product_candidates


def post(client, path, body):
    return client.post(
        path,
        json=body,
        headers={"Idempotency-Key": str(uuid4())},
    )


def png_bytes(color: str) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(output, format="PNG")
    return output.getvalue()


def upload(client, service, name, data):
    response = client.post(
        f"/api/services/{service['service_ref']}/attachments",
        files={"file": (name, data, "image/png")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    return response.json()


def seed_reviewed_competition_sops():
    manifest, _ = load_competition_sop_manifest()
    creator = User(
        id="multimodal-sop-creator",
        email="multimodal-sop-creator@test.invalid",
        name="Multimodal SOP Creator",
        password="not-used",
        role="seller",
    )
    reviewer = User(
        id="multimodal-sop-reviewer",
        email="multimodal-sop-reviewer@test.invalid",
        name="Multimodal SOP Reviewer",
        password="not-used",
        role="seller",
    )
    source_products = {
        source_id: item.product for item in manifest.sops for source_id in item.source_ids
    }
    with SessionLocal.begin() as db:
        db.add_all([creator, reviewer])
        db.add_all(
            [
                Document(
                    id=source_id,
                    title=f"Competition source {source_id}",
                    url=f"competition://fixture/{source_id}",
                    kind="competition_qa",
                    language="en",
                    sha256="a" * 64,
                    product_numbers=[product],
                    visibility="public",
                )
                for source_id, product in source_products.items()
            ]
        )
    with SessionLocal.begin() as db:
        seed_competition_sops(db, creator.id, reviewer.id)


def test_first_turn_waits_for_uploads_and_binds_selected_attachments(
    client,
    monkeypatch,
):
    identify(client)
    monkeypatch.setattr(get_settings(), "llm_vision", True)
    created = post(
        client,
        "/api/services",
        {"content": "请识别图片中的产品和破损位置", "defer_analysis": True},
    ).json()
    assert created["run"] is None

    first = upload(client, created, "first.png", png_bytes("red"))
    first_id = first["attachments"][-1]["id"]
    second = upload(client, first, "second.png", png_bytes("blue"))
    second_id = second["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": second["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [second_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["messages"][0]["attachment_refs"] == [second_id]
    with SessionLocal() as db:
        job = db.scalar(select(Job).where(Job.message_id == created["messages"][0]["id"]))
        assert job and job.use_images is True

    other = post(
        client,
        "/api/services",
        {"content": "另一个服务"},
    ).json()
    rejected = post(
        client,
        f"/api/services/{other['service_ref']}/messages",
        {
            "content": "不要串用上一项服务的图",
            "expected_version": other["version"],
            "attachment_refs": [first_id],
            "use_images": False,
        },
    )
    assert rejected.status_code == 422


def test_understanding_provider_failure_falls_back_for_angry_image_turn(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_vision", True)
    retrieval_calls = []

    def scoped_retrieval(_images, **kwargs):
        retrieval_calls.append(kwargs)
        return []

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", scoped_retrieval)
    calls = []

    async def fail_understanding(_schema, _instruction, _data, _runtime, images=(), **kwargs):
        calls.append((list(images), kwargs, _data))
        raise ProviderError("PROVIDER_OR_SCHEMA_ERROR")

    monkeypatch.setattr("app.agent.graph.structured", fail_understanding)
    created = post(
        client,
        "/api/services",
        {"content": "T2080 你们产品怎么这么垃圾", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "angry.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text

    assert asyncio.run(run_one())
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["run"]["run_status"] == "completed"
    assert calls and len(calls[0][0]) == 1
    assert calls[0][1]["profile"] == "understanding"
    assert calls[0][2]["product_scope"]["status"] == "exact_product"
    assert calls[0][2]["product_scope"]["allowed_product_numbers"] == ["T2080"]
    assert retrieval_calls == []
    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        assert service
        assert service.agent_state["emotion"]["assessment"]["level"] == "enraged"
        assert (
            service.agent_state["service_context"]["understanding_source"]
            == "deterministic_fallback"
        )


def test_actionable_text_bypasses_failed_visual_gate_and_starts_sop(
    client,
    monkeypatch,
):
    identify(client)
    seed_reviewed_competition_sops()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_vision", True)
    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", lambda _images: [])

    created = post(
        client,
        "/api/services",
        {
            "content": "扫地机器人 S1 Pro 充不上电，指示灯闪烁",
            "defer_analysis": True,
        },
    ).json()
    uploaded = upload(client, created, "charging.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text

    assert asyncio.run(run_one())
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["product"].endswith("T2080")
    assert actual["action_card"]["kind"] == "step"
    assert actual["next_action"] == "确认基站已通电，并检查屏幕及水箱内部指示灯是否亮起。"
    assert "当前图片无法形成可核验的区域证据" not in actual["messages"][-1]["content"]

    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        clarification = db.scalar(
            select(Evidence).where(
                Evidence.session_id == service.id,
                Evidence.field == "visual_clarification",
            )
        )
        assert clarification.value["value"]["blocking"] is False


def test_text_category_scopes_catalog_before_visual_model_call(client, monkeypatch):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)
    retrieval_calls = []
    model_calls = []

    def scoped_retrieval(_images, **kwargs):
        retrieval_calls.append(kwargs)
        return []

    async def fail_understanding(_schema, _instruction, data, _runtime, images=(), **_kwargs):
        model_calls.append((data, list(images)))
        raise ProviderError("PROVIDER_OR_SCHEMA_ERROR")

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", scoped_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", fail_understanding)
    created = post(
        client,
        "/api/services",
        {"content": "扫地机器人充不上电", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "robovac.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    assert retrieval_calls[0]["categories"] == ("RoboVac",)
    assert model_calls and len(model_calls[0][1]) == 1
    scope = model_calls[0][0]["product_scope"]
    assert scope["status"] == "category"
    assert scope["categories"] == ["RoboVac"]
    assert "T2080" in scope["allowed_product_numbers"]
    assert scope["catalog"] == []


def test_image_only_uses_one_vision_pass_then_scoped_local_retrieval(client, monkeypatch):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)
    retrieval_calls = []
    model_calls = []

    def scoped_retrieval(_images, **kwargs):
        retrieval_calls.append(kwargs)
        return [
            VisualProductCandidate(
                product_number="T2080",
                product_id="a085g00000GjKGLAA3",
                product_name="eufy S1 Pro",
                category="RoboVac",
                confidence_bps=7200,
                evidence_refs=["visual-attachment"],
                retrieval_version="catalog-test.v1",
                visual_cues=["catalog_image_similarity"],
            ),
        ]

    async def staged_model(schema, _instruction, data, _runtime, images=(), **kwargs):
        model_calls.append((schema, data, list(images), kwargs))
        assert schema is MaterialIntake
        return MaterialIntake(
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="product_photo",
                    confidence_bps=9600,
                    category_candidates=[
                        ProductCategoryCandidate(
                            category="RoboVac",
                            confidence_bps=9200,
                            visual_cues=["round robot body"],
                        )
                    ],
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", scoped_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", staged_model)
    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我分析设备的问题。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "device.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    assert [call[0] for call in model_calls] == [MaterialIntake]
    assert model_calls[0][3]["profile"] == "material"
    assert "RoboVac" in model_calls[0][1]["allowed_categories"]
    assert retrieval_calls[0]["limit"] == 8
    assert retrieval_calls[0]["categories"] == ("RoboVac",)
    assert "T2080" in retrieval_calls[0]["product_numbers"]
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["action_card"]["field"] == "product"
    assert [item["value"] for item in actual["action_card"]["options"]] == ["T2080"]
    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        candidate_fact = db.scalar(
            select(Evidence).where(
                Evidence.session_id == service.id,
                Evidence.field == "visual_catalog_candidates",
            )
        )
        first_candidate = candidate_fact.value["value"]["candidates"][0]
        assert first_candidate["product_number"] == "T2080"
        assert first_candidate["product_id"] == "a085g00000GjKGLAA3"
        assert first_candidate["retrieval_version"] == "catalog-test.v1"


def test_confirming_product_photo_candidate_asks_for_symptom_not_fault_closeup(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)

    async def product_photo_model(schema, _instruction, _data, _runtime, images=(), **_kwargs):
        assert schema is MaterialIntake
        assert images
        return MaterialIntake(
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="product_photo",
                    confidence_bps=9600,
                    category_candidates=[
                        ProductCategoryCandidate(
                            category="RoboVac",
                            confidence_bps=9400,
                            visual_cues=["robot vacuum"],
                        )
                    ],
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.structured", product_photo_model)
    monkeypatch.setattr(
        "app.agent.graph.retrieve_visual_product_candidates",
        lambda *_args, **_kwargs: [
            VisualProductCandidate(
                product_number="T2080",
                product_id="a085g00000GjKGLAA3",
                product_name="eufy S1 Pro",
                category="RoboVac",
                confidence_bps=7200,
                evidence_refs=["visual-attachment"],
                retrieval_version="catalog-test.v1",
                visual_cues=["catalog_image_similarity"],
            )
        ],
    )
    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我分析设备的问题。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "device.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())
    first = client.get(f"/api/services/{created['service_ref']}").json()
    assert first["action_card"]["field"] == "product"

    monkeypatch.setattr(settings, "llm_api_key", "")
    selected = post(
        client,
        f"/api/services/{created['service_ref']}/materials",
        {
            "expected_version": first["version"],
            "field": "product",
            "value": "T2080",
        },
    )
    assert selected.status_code == 200, selected.text
    assert asyncio.run(run_one())
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    reply = actual["messages"][-1]["content"]
    assert "请描述设备现象" in reply
    assert "无法形成可核验的区域证据" not in reply
    assert "补拍故障部位" not in reply
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        clarification = db.scalar(
            select(Evidence).where(
                Evidence.session_id == stored.id,
                Evidence.field == "visual_clarification",
            )
        )
        assert clarification.value["value"]["blocking"] is False


def test_first_image_purchase_proof_skips_dino_and_resolves_unique_product(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)
    model_calls = []

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("purchase proof must not enter the visual product index")

    async def invoice_model(schema, _instruction, data, _runtime, images=(), **kwargs):
        model_calls.append((schema, data, list(images), kwargs))
        assert schema is MaterialIntake
        return MaterialIntake(
            order_ref="Anker012",
            seller="Anker Technology (UK) Ltd.",
            purchase_date="2024-10-09",
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="purchase_proof",
                    confidence_bps=9800,
                    product_names=[
                        "eufy X10 Pro Omni",
                        "6-Pack Large Capacity Anti-Bacterial Dust Bags",
                    ],
                    visible_text="Invoice No.: Anker012",
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", unexpected_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", invoice_model)
    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我处理。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "invoice.png", png_bytes("white"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    assert [call[0] for call in model_calls] == [MaterialIntake]
    assert model_calls[0][3]["profile"] == "material"
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["action_card"] is None
    assert actual["product"] == "eufy Clean X10 Pro Omni · T2351"
    assert "请选择本次需要处理的产品" not in actual["messages"][-1]["content"]

    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        assert service
        evidence = {
            item.field: item
            for item in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
        }
        assert evidence["purchase_proof"].status == "inferred"
        assert evidence["purchase_proof"].value["value"] == attachment_id
        assert evidence["order_ref"].status == "inferred"
        assert evidence["order_ref"].value["value"] == "Anker012"
        assert evidence["product"].status == "confirmed"
        assert evidence["product"].value["value"] == "T2351"
        assert evidence["product"].sources[-1]["id"] == attachment_id
        assert evidence["product"].sources[-1]["kind"] == "deterministic_match"
        assert service.agent_state["pending_product_category"] is None
        assert service.agent_state["material_context"]["purchase_proof_refs"] == [attachment_id]


def test_purchase_proof_added_after_fault_uses_compact_intake_and_keeps_issue_context(
    client,
    monkeypatch,
):
    identify(client)
    seed_reviewed_competition_sops()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    created = post(
        client,
        "/api/services",
        {"content": "T2080 充不上电，指示灯闪烁"},
    ).json()
    assert asyncio.run(run_one())
    service = client.get(f"/api/services/{created['service_ref']}").json()

    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)
    model_calls = []

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("a later purchase proof must not enter the visual product index")

    async def invoice_model(schema, _instruction, _data, _runtime, images=(), **kwargs):
        model_calls.append((schema, list(images), kwargs))
        assert schema is MaterialIntake
        return MaterialIntake(
            order_ref="Anker016",
            purchase_date="2026-04-01",
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="purchase_proof",
                    confidence_bps=9800,
                    product_names=["eufy S1 Pro"],
                    visible_text=(
                        "Order Summary\nOrder placed April 1, 2026\n"
                        "Order # Anker016\neufy S1 Pro"
                    ),
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", unexpected_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", invoice_model)
    uploaded = upload(client, service, "order-summary.png", png_bytes("white"))
    attachment_id = uploaded["attachments"][-1]["id"]
    response = post(
        client,
        f"/api/services/{created['service_ref']}/messages",
        {
            "content": "我再补充一张图片",
            "expected_version": uploaded["version"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert response.status_code == 200, response.text
    assert asyncio.run(run_one())

    assert [call[0] for call in model_calls] == [MaterialIntake]
    assert model_calls[0][2]["profile"] == "material"
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    buyer_messages = [item["content"] for item in actual["messages"] if item["role"] == "buyer"]
    assert buyer_messages == ["T2080 充不上电，指示灯闪烁", "我再补充一张图片"]
    assert any("充不上电" in task["detail"] for task in actual["tasks"])
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        evidence = {
            item.field: item
            for item in db.scalars(select(Evidence).where(Evidence.session_id == stored.id))
        }
        assert evidence["purchase_proof"].value["value"] == attachment_id
        assert evidence["order_ref"].value["value"] == "Anker016"
        assert stored.agent_state["service_context"]["understanding_source"] == (
            "material_model_and_deterministic"
        )


@pytest.mark.parametrize(
    (
        "order_ref",
        "purchase_date",
        "seller",
        "product_name",
        "visible_text",
        "expected_resolved",
    ),
    [
        (
            "Anker016",
            "2026-04-01",
            None,
            "eufy Security Heated Wearable Breast Pump S1 Pro",
            "Order Summary\nOrder placed April 1, 2026 | Order # Anker016\n"
            "eufy Security Heated Wearable Breast Pump S1 Pro\nGrand Total: $249.99",
            True,
        ),
        (
            "Anker013",
            "2026-08-27",
            "Anker EufyHome",
            "eufy Security Heated Wearable Breast Pump",
            "Order Summary\nOrder placed August 27, 2026\nOrder # Anker013\n"
            "eufy Security Heated Wearable Breast Pump\n"
            "Sold by: Anker EufyHome\nGrand Total: $349.98",
            False,
        ),
    ],
)
def test_compact_material_fallback_routes_order_summary_without_dino(
    client,
    monkeypatch,
    order_ref,
    purchase_date,
    seller,
    product_name,
    visible_text,
    expected_resolved,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)
    model_calls = []

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("order summary must not enter the visual product index")

    async def staged_model(schema, _instruction, _data, _runtime, images=(), **kwargs):
        model_calls.append((schema, list(images), kwargs))
        assert schema is MaterialIntake
        return MaterialIntake(
            order_ref=order_ref,
            purchase_date=purchase_date,
            seller=seller,
            field_confidences_bps={
                "order_ref": 9800,
                "purchase_date": 9600,
                **({"seller": 9500} if seller else {}),
            },
            material_analyses=[
                {
                    "attachment_index": 0,
                    "material_type": "order_or_logistics",
                    "confidence_bps": 6500,
                    "product_names": [product_name],
                    "visible_text": visible_text,
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", unexpected_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", staged_model)
    created = post(
        client,
        "/api/services",
        {"content": "我要查保修，这是购买凭证。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, f"{order_ref}.png", png_bytes("white"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    assert [call[0] for call in model_calls] == [MaterialIntake]
    assert all(call[1] for call in model_calls)
    assert all(call[2]["profile"] == "material" for call in model_calls)
    actual = client.get(f"/api/services/{created['service_ref']}").json()
    if expected_resolved:
        assert actual["action_card"]["field"] == "order_ref"
        assert actual["action_card"]["options"] == [
            {"value": order_ref, "label": f"确认订单号 {order_ref}", "package": None}
        ]
        assert "已从购买凭证读取到订单号" in actual["messages"][-1]["content"]
        assert actual["product"].endswith("T8D04")
    else:
        assert actual["action_card"]["field"] == "product"
        assert [item["value"] for item in actual["action_card"]["options"]] == ["T8D04"]
        assert actual["product"] == "待识别产品"

    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        assert service
        evidence = {
            item.field: item
            for item in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
        }
        assert evidence["purchase_proof"].value["value"] == attachment_id
        assert evidence["order_ref"].value["value"] == order_ref
        assert evidence["purchase_date"].value["value"] == purchase_date
        if seller:
            assert evidence["seller"].value["value"] == seller
        if expected_resolved:
            assert evidence["product"].status == "confirmed"
            assert evidence["product"].value["value"] == "T8D04"
        else:
            assert "product" not in evidence
        assert (
            service.agent_state["service_context"]["understanding_source"]
            == "material_model_and_deterministic"
        )
        assert service.agent_state["material_context"]["analyses"][0]["material_type"] == (
            "purchase_proof"
        )


def test_invoice_ocr_overrides_wrong_product_label_and_recovers_fields(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("invoice OCR must not enter the visual product index")

    async def mislabeled_invoice_model(
        schema,
        _instruction,
        _data,
        _runtime,
        images=(),
        **_kwargs,
    ):
        assert schema is MaterialIntake
        assert images
        return MaterialIntake(
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="product_label",
                    confidence_bps=6000,
                    visible_text=(
                        "Invoice Preview\nInvoice\nInvoice No.: Anker012\n"
                        "Invoice Date: 2024-10-09 12:21:36\n"
                        "Delivery Date: 2024-10-10 09:21:33\n"
                        "Order Number: Anker012\n\nIssued By\n"
                        "Anker Technology (UK) Ltd.\n"
                        "Description Quantity Unit Price Total Price\n"
                        "udy X10 Pro Omi 1 £492.27 £492.27\n"
                        "Dust Bags, Compatible with Eufy Clean X10 Pro "
                        "with Self-Empty Station\nItems Total £507.49\n"
                        "VAT £101.50\nGrand Total £608.99\n"
                        "Thank You for Choosing AnkerDirect!"
                    ),
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", unexpected_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", mislabeled_invoice_model)
    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我分析设备的问题。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "invoice.png", png_bytes("white"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["action_card"] is None
    assert actual["product"] == "eufy Clean X10 Pro Omni · T2351"
    assert "请选择本次需要处理的产品" not in actual["messages"][-1]["content"]

    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        assert service
        evidence = {
            item.field: item
            for item in db.scalars(select(Evidence).where(Evidence.session_id == service.id))
        }
        assert evidence["purchase_proof"].value["value"] == attachment_id
        assert evidence["order_ref"].value["value"] == "Anker012"
        assert evidence["purchase_date"].value["value"] == "2024-10-09"
        assert evidence["seller"].value["value"] == "Anker Technology (UK) Ltd."
        assert evidence["product"].status == "confirmed"
        assert evidence["product"].value["value"] == "T2351"
        assert service.agent_state["pending_product_category"] is None
        analysis = service.agent_state["material_context"]["analyses"][0]
        assert analysis["material_type"] == "purchase_proof"


def test_purchase_proof_with_two_high_confidence_products_keeps_confirmation_card(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_understand_model", "vision-test-model")
    monkeypatch.setattr(settings, "llm_vision", True)

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("purchase proof must not enter the visual product index")

    async def multi_product_invoice_model(
        schema,
        _instruction,
        _data,
        _runtime,
        images=(),
        **_kwargs,
    ):
        assert schema is MaterialIntake
        assert images
        return MaterialIntake(
            material_analyses=[
                MaterialAnalysis(
                    attachment_index=0,
                    material_type="purchase_proof",
                    confidence_bps=9800,
                    product_names=["T2080", "T2351"],
                    visible_text=(
                        "Invoice\nInvoice No.: MULTI-01\nInvoice Date: 2024-10-09\n"
                        "Issued By: Anker Technology (UK) Ltd.\n"
                        "T2080 1 £999.00\nT2351 1 £699.00\nGrand Total £1698.00"
                    ),
                )
            ],
        )

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", unexpected_retrieval)
    monkeypatch.setattr("app.agent.graph.structured", multi_product_invoice_model)
    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我分析设备的问题。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "invoice.png", png_bytes("white"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text
    assert asyncio.run(run_one())

    actual = client.get(f"/api/services/{created['service_ref']}").json()
    assert actual["action_card"]["field"] == "product"
    assert {item["value"] for item in actual["action_card"]["options"]} == {
        "T2080",
        "T2351",
    }
    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        product = db.scalar(
            select(Evidence).where(
                Evidence.session_id == service.id,
                Evidence.field == "product",
            )
        )
        assert product is None


def test_category_model_fallback_reuses_image_after_user_selects_category(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_vision", True)
    retrieval_calls = []

    def scoped_retrieval(_images, **kwargs):
        retrieval_calls.append(kwargs)
        return [
            VisualProductCandidate(
                product_number="T2080",
                product_id="a085g00000GjKGLAA3",
                product_name="eufy S1 Pro",
                category="RoboVac",
                confidence_bps=7200,
                evidence_refs=["visual-attachment"],
                retrieval_version="catalog-test.v1",
                visual_cues=["catalog_image_similarity"],
            ),
        ]

    monkeypatch.setattr("app.agent.graph.retrieve_visual_product_candidates", scoped_retrieval)

    created = post(
        client,
        "/api/services",
        {"content": "我上传了图片，请帮我分析设备的问题。", "defer_analysis": True},
    ).json()
    uploaded = upload(client, created, "device.png", png_bytes("red"))
    attachment_id = uploaded["attachments"][-1]["id"]
    started = post(
        client,
        f"/api/services/{created['service_ref']}/start-analysis",
        {
            "expected_version": uploaded["version"],
            "message_id": created["messages"][0]["id"],
            "attachment_refs": [attachment_id],
            "use_images": True,
        },
    )
    assert started.status_code == 200, started.text

    assert asyncio.run(run_one())
    first = client.get(f"/api/services/{created['service_ref']}").json()
    assert first["action_card"]["field"] == "product_category"
    assert retrieval_calls == []

    selected = post(
        client,
        f"/api/services/{created['service_ref']}/materials",
        {
            "expected_version": first["version"],
            "field": "product_category",
            "value": "RoboVac",
        },
    )
    assert selected.status_code == 200, selected.text
    assert asyncio.run(run_one())
    with SessionLocal() as db:
        service = db.scalar(select(Service).where(Service.service_ref == created["service_ref"]))
        assert service and service.product == "待识别产品"
        card = service.agent_state["action_card"]
        assert card["field"] == "product"
        assert [item["value"] for item in card["options"]] == ["T2080"]
        assert "请选择实际产品" in service.agent_state["response"]["content"]
        assert "补拍" not in service.agent_state["response"]["content"]
    assert retrieval_calls
    assert retrieval_calls[0]["categories"] == ("RoboVac",)
    assert "T2080" in retrieval_calls[0]["product_numbers"]


def test_explicit_text_model_outranks_conflicting_visual_match():
    bottle_washer_id = "a08e2000008jEi9AAE"
    parsed = ProductIdentification(
        candidates=[
            IdentifyCandidate(
                product_id=bottle_washer_id,
                name="",
                model="",
                category="",
                confidence_bps=9950,
            )
        ]
    )

    candidates = _merged_candidates(
        parsed,
        {bottle_washer_id: 9999},
        "文字说明：我的设备型号是 T2080，无法充电",
    )

    assert candidates[0].model == "T2080"
    assert candidates[0].confidence_bps == 10000
    assert candidates[0].confidence_bps - candidates[1].confidence_bps >= 400


def test_standalone_identification_requires_category_but_explicit_pn_skips_vision(
    tmp_path,
    monkeypatch,
):
    image_path = tmp_path / "device.png"
    image_path.write_bytes(png_bytes("red"))
    monkeypatch.setattr(get_settings(), "llm_api_key", "")

    def unexpected_retrieval(*_args, **_kwargs):
        raise AssertionError("exact text product must skip image retrieval")

    async def unexpected_vision(*_args, **_kwargs):
        raise AssertionError("exact text product must skip vision identification")

    monkeypatch.setattr(
        "app.product_identify.retrieve_visual_product_candidates",
        unexpected_retrieval,
    )
    monkeypatch.setattr("app.product_identify._vlm_identify", unexpected_vision)

    category_required = asyncio.run(identify_products([image_path]))
    assert category_required["status"] == "category"
    assert category_required["category_options"]

    explicit = asyncio.run(identify_products([image_path], "T2080 充不上电，指示灯闪烁"))
    assert explicit["status"] == "auto"
    assert explicit["candidates"][0]["model"] == "T2080"


def test_standalone_identification_runs_category_then_product_model(
    tmp_path,
    monkeypatch,
):
    image_path = tmp_path / "device.png"
    image_path.write_bytes(png_bytes("red"))
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "configured-for-test")
    monkeypatch.setattr(settings, "llm_identify_model", "vision-test-model")
    calls = []

    async def category_model(_inputs):
        calls.append("category")
        return ProductCategoryIdentification(
            ranking=[
                {
                    "category": "RoboVac",
                    "confidence_bps": 9300,
                    "visual_cues": ["round robot body"],
                }
            ]
        )

    def scoped_retrieval(_inputs, **kwargs):
        calls.append(("retrieval", kwargs))
        return [
            VisualProductCandidate(
                product_number="T2080",
                product_id="a085g00000GjKGLAA3",
                product_name="eufy S1 Pro",
                category="RoboVac",
                confidence_bps=7200,
                evidence_refs=["visual-attachment"],
                retrieval_version="catalog-test.v1",
                visual_cues=["catalog_image_similarity"],
            )
        ]

    async def product_model(_inputs, candidates, _extra_text):
        calls.append(("product", candidates))
        return ProductIdentification(
            candidates=[
                IdentifyCandidate(
                    product_id="a085g00000GjKGLAA3",
                    name="",
                    model="",
                    category="",
                    confidence_bps=9200,
                )
            ]
        )

    monkeypatch.setattr("app.product_identify._vlm_category", category_model)
    monkeypatch.setattr("app.product_identify.retrieve_visual_product_candidates", scoped_retrieval)
    monkeypatch.setattr("app.product_identify._vlm_identify", product_model)

    result = asyncio.run(identify_products([image_path]))

    assert calls[0] == "category"
    assert calls[1][0] == "retrieval"
    assert calls[1][1]["categories"] == ("RoboVac",)
    assert calls[2][0] == "product"
    assert result["status"] == "auto"
    assert result["candidates"][0]["model"] == "T2080"


def test_short_video_is_sampled_with_source_timestamps(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    media_dir = tmp_path / "media"
    upload_dir.mkdir()
    monkeypatch.setattr(get_settings(), "upload_dir", str(upload_dir))
    monkeypatch.setattr(get_settings(), "media_cache_dir", str(media_dir))
    attachment_id = str(uuid4())
    path = upload_dir / attachment_id
    subprocess.run(
        [
            ffmpeg_executable(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=96x64:d=4",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mp4",
            "-y",
            str(path),
        ],
        check=True,
    )
    attachment = SimpleNamespace(
        id=attachment_id,
        mime="video/mp4",
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    prepared = prepare_visual_inputs([attachment])
    assert not prepared.issues
    assert len(prepared.inputs) == 2
    assert all(item.source_attachment_id == attachment_id for item in prepared.inputs)
    assert [item.frame_index for item in prepared.inputs] == [0, 1]
    assert [item.timestamp_ms for item in prepared.inputs] == [1000, 3000]


def test_video_scene_changes_and_audio_track_are_prepared(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    media_dir = tmp_path / "media"
    upload_dir.mkdir()
    monkeypatch.setattr(get_settings(), "upload_dir", str(upload_dir))
    monkeypatch.setattr(get_settings(), "media_cache_dir", str(media_dir))
    attachment_id = str(uuid4())
    path = upload_dir / attachment_id
    subprocess.run(
        [
            ffmpeg_executable(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=96x64:rate=10:duration=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:sample_rate=16000:duration=6",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mp4",
            "-y",
            str(path),
        ],
        check=True,
    )
    attachment = SimpleNamespace(
        id=attachment_id,
        mime="video/mp4",
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )

    prepared = prepare_visual_inputs([attachment])

    assert not prepared.issues
    assert prepared.video_tracks[0].selection_mode == "adaptive_scene_change"
    assert prepared.video_tracks[0].audio_path is not None
    assert prepared.video_tracks[0].audio_path.read_bytes()[:4] == b"RIFF"
    assert all(item.selection_reason == "adaptive_scene_change" for item in prepared.inputs)


def test_missing_part_requires_trusted_bom_and_complete_views(tmp_path, monkeypatch):
    observations = [
        VisualEvidence(
            observation_id=f"visual-{index}",
            attachment_ref="attachment-1",
            observation_type="part_presence",
            description="安装位置清晰可见，未看到侧刷",
            quality="clear",
            part_id="side_brush",
            presence="absent",
            coverage="full",
            view_label=view,
            confidence_bps=9000,
        )
        for index, view in enumerate(["underside_overview", "side_brush_mount"])
    ]
    fail_closed = assess_part_evidence("T2080", observations, missing_claimed=True)
    assert fail_closed["missing_confirmed"] is False
    assert fail_closed["requires_clarification"] is True
    assert "MANIFEST_IDENTIFICATION_ONLY" in fail_closed["reason_codes"]

    manifest = tmp_path / "parts.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": "part-manifest.v1",
                "manifest_version": "test-official-v1",
                "provenance": "Test-only trusted fixture",
                "products": [
                    {
                        "product_number": "T2080",
                        "trust": "official_bom",
                        "parts": [
                            {
                                "part_id": "side_brush",
                                "name": "侧刷",
                                "aliases": [],
                                "expected": True,
                                "required_views": [
                                    "underside_overview",
                                    "side_brush_mount",
                                ],
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(get_settings(), "part_manifest_path", str(manifest))
    confirmed = assess_part_evidence("T2080", observations, missing_claimed=True)
    assert confirmed["missing_confirmed"] is True
    assert confirmed["requires_clarification"] is False
    unsafe = assess_part_evidence(
        "UNKNOWN",
        [
            VisualEvidence(
                observation_id="visual-safety",
                attachment_ref="attachment-1",
                observation_type="safety_hazard",
                description="可见烧蚀痕迹",
                damage_type="burn",
                severity="safety",
            )
        ],
    )
    assert unsafe["safety_hazard"] is True


def test_visual_region_rejects_coordinates_outside_image():
    with pytest.raises(ValidationError):
        VisualRegion(x_bps=9000, y_bps=0, width_bps=2000, height_bps=1000)


def test_catalog_visual_retrieval_returns_ranked_candidates(tmp_path, monkeypatch):
    image_root = tmp_path / "catalog"
    product_images = image_root / "product_images"
    product_images.mkdir(parents=True)
    profiles = []
    for product_number, color in (("RED1", "red"), ("BLUE1", "blue")):
        path = product_images / f"{product_number}.png"
        path.write_bytes(png_bytes(color))
        profiles.append(
            {
                "product_id": f"id-{product_number}",
                "product_name": f"{color} product",
                "model_number": product_number,
                "first_category": "test",
                "images": [
                    {
                        "relative_path": f"product_images/{product_number}.png",
                        "media_type": "image/png",
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "bytes": path.stat().st_size,
                    }
                ],
            }
        )
    profile_path = tmp_path / "profiles.json"
    profile_path.write_text(json.dumps(profiles), encoding="utf-8")
    query_path = tmp_path / "query.png"
    query_path.write_bytes(png_bytes("red"))
    monkeypatch.setattr(get_settings(), "product_catalog_path", str(profile_path))
    monkeypatch.setattr(get_settings(), "product_asset_root", str(image_root))
    monkeypatch.setattr(get_settings(), "visual_embedding_enabled", False)
    candidates = retrieve_visual_product_candidates(
        [
            VisualInput(
                id="query",
                source_attachment_id="attachment-query",
                path=query_path,
                mime="image/png",
                sha256=hashlib.sha256(query_path.read_bytes()).hexdigest(),
            )
        ],
        limit=2,
    )
    assert [item.product_number for item in candidates] == ["RED1", "BLUE1"]
    assert candidates[0].score_kind == "rank_score"
    assert candidates[0].evidence_refs == ["attachment-query"]

    scoped = retrieve_visual_product_candidates(
        [
            VisualInput(
                id="query",
                source_attachment_id="attachment-query",
                path=query_path,
                mime="image/png",
                sha256=hashlib.sha256(query_path.read_bytes()).hexdigest(),
            )
        ],
        limit=2,
        categories=("test",),
        product_numbers=("BLUE1",),
    )
    assert [item.product_number for item in scoped] == ["BLUE1"]


def test_catalog_visual_embedding_retrieval_uses_cosine_top_k(tmp_path, monkeypatch):
    profiles = [
        {
            "product_id": "id-near",
            "product_name": "near product",
            "model_number": "NEAR1",
            "first_category": "test",
            "images": [],
        },
        {
            "product_id": "id-far",
            "product_name": "far product",
            "model_number": "FAR1",
            "first_category": "test",
            "images": [],
        },
    ]
    profile_path = tmp_path / "profiles.json"
    profile_path.write_text(json.dumps(profiles), encoding="utf-8")
    query_path = tmp_path / "query.png"
    query_path.write_bytes(png_bytes("red"))
    settings = get_settings()
    monkeypatch.setattr(settings, "product_catalog_path", str(profile_path))
    monkeypatch.setattr(settings, "visual_embedding_enabled", True)
    monkeypatch.setattr(
        "app.visual_catalog._catalog_embedding_index",
        lambda: {
            "NEAR1": np.asarray([1.0, 0.0], dtype=np.float32),
            "FAR1": np.asarray([0.0, 1.0], dtype=np.float32),
        },
    )
    monkeypatch.setattr(
        "app.visual_catalog._encode_image_paths",
        lambda _paths: np.asarray([[0.9, 0.1]], dtype=np.float32),
    )

    candidates = retrieve_visual_product_candidates(
        [
            VisualInput(
                id="query",
                source_attachment_id="attachment-query",
                path=query_path,
                mime="image/png",
                sha256=hashlib.sha256(query_path.read_bytes()).hexdigest(),
            )
        ],
        limit=2,
        categories=("test",),
    )

    assert [item.product_number for item in candidates] == ["NEAR1", "FAR1"]
    assert candidates[0].retrieval_version == "catalog-dinov2-small.v1"
    assert candidates[0].visual_cues == ["catalog_visual_embedding_similarity"]
