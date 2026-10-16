import asyncio
import hashlib
import io
import json
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select
from test_api import identify

from app.agent.parts import assess_part_evidence
from app.agent.provider import ProviderError
from app.agent.schemas import VisualEvidence, VisualProductCandidate, VisualRegion
from app.agent.sop_seed import load_competition_sop_manifest, seed_competition_sops
from app.config import get_settings
from app.db import Document, Evidence, Job, Service, SessionLocal, User
from app.media import VisualInput, ffmpeg_executable, prepare_visual_inputs
from app.model import run_one
from app.product_identify import (
    IdentifyCandidate,
    ProductIdentification,
    _merged_candidates,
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
        source_id: item.product
        for item in manifest.sops
        for source_id in item.source_ids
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
    monkeypatch.setattr(
        "app.agent.graph.retrieve_visual_product_candidates", lambda _images: []
    )
    calls = []

    async def fail_understanding(
        _schema, _instruction, _data, _runtime, images=(), **kwargs
    ):
        calls.append((list(images), kwargs))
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
    with SessionLocal() as db:
        service = db.scalar(
            select(Service).where(Service.service_ref == created["service_ref"])
        )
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
    monkeypatch.setattr(
        "app.agent.graph.retrieve_visual_product_candidates", lambda _images: []
    )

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
        service = db.scalar(
            select(Service).where(Service.service_ref == created["service_ref"])
        )
        clarification = db.scalar(
            select(Evidence).where(
                Evidence.session_id == service.id,
                Evidence.field == "visual_clarification",
            )
        )
        assert clarification.value["value"]["blocking"] is False


def test_image_only_unknown_product_returns_visual_candidate_cards_before_retake(
    client,
    monkeypatch,
):
    identify(client)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_model", "")
    monkeypatch.setattr(settings, "llm_vision", True)
    monkeypatch.setattr(
        "app.agent.graph.retrieve_visual_product_candidates",
        lambda _images: [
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
            VisualProductCandidate(
                product_number="T6010",
                product_id="a08e2000008jEi9AAE",
                product_name="eufy Bottle Washer S1 Pro",
                category="Kitchen",
                confidence_bps=6800,
                evidence_refs=["visual-attachment"],
                retrieval_version="catalog-test.v1",
                visual_cues=["catalog_image_similarity"],
            ),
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
    with SessionLocal() as db:
        service = db.scalar(
            select(Service).where(Service.service_ref == created["service_ref"])
        )
        assert service and service.product == "待识别产品"
        card = service.agent_state["action_card"]
        assert card["field"] == "product"
        assert [item["value"] for item in card["options"]] == ["T2080", "T6010"]
        assert "请选择实际产品" in service.agent_state["response"]["content"]
        assert "补拍" not in service.agent_state["response"]["content"]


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
