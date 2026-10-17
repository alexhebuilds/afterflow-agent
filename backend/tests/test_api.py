import asyncio
import hashlib
import io
import json
import subprocess
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app.agent.domain import ensure_satisfaction_invitation, facts
from app.auth import hash_password
from app.config import get_settings
from app.db import (
    Chunk,
    Document,
    Job,
    Service,
    SessionLocal,
    StaffWorkItem,
    Task,
    User,
    now,
)
from app.knowledge import tokens
from app.main import app
from app.media import ffmpeg_executable
from app.model import run_one


def identify(client, role="buyer", email=None):
    identity = client.get("/api/auth/me").json()
    client.headers["X-CSRF-Token"] = identity["csrf"]
    if role != "visitor":
        email = email or f"{uuid4()}@example.test"
        if role == "seller":
            with SessionLocal.begin() as db:
                db.add(
                    User(
                        email=email,
                        name="测试工作人员",
                        password=hash_password("test-pass-12345"),
                        role="seller",
                    )
                )
        response = post(
            client,
            "/api/auth/login" if role == "seller" else "/api/auth/register",
            {
                "email": email,
                "name": "测试账号",
                "password": "test-pass-12345",
            },
        )
        assert response.status_code == 200, response.text
        identity = response.json()
        client.headers["X-CSRF-Token"] = identity["csrf"]
    return identity


def post(client, path, body=None, key=None, **kwargs):
    return client.post(path, json=body, headers={"Idempotency-Key": key or str(uuid4())}, **kwargs)


def create(client, content="扫地机器人清洁后仍有异响", key=None):
    response = post(client, "/api/services", {"content": content}, key)
    assert response.status_code == 201, response.text
    return response.json()


def act(client, service, action, **kwargs):
    return post(
        client,
        f"/api/services/{service['service_ref']}/actions",
        {
            "action": action,
            "expected_version": service["version"],
            **kwargs,
        },
    )


def source():
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="official-manual",
                title="官方测试说明书片段",
                url="https://service.eufy.com/",
                kind="manual",
                sha256="a" * 64,
                product_numbers=["T2080"],
            )
        )
        db.flush()
        db.add(
            Chunk(
                id="official-manual:1",
                document_id="official-manual",
                page=1,
                content="清洁滤网后，应等待滤网完全干燥，再重新安装滤网。",
            )
        )


def test_real_health_and_legacy_routes_are_removed(client):
    assert client.get("/api/health").json()["storage"] == "postgresql"
    assert client.get("/api/health").json()["capabilities"]["ai"] is False
    standards = client.get("/api/service-standards").json()
    assert standards["schema_version"] == "service-standards.v1"
    assert standards["max_questions_per_response"] == 1
    assert len(standards["rules"]) == 9
    assert "instruction" not in standards["rules"][0]
    assert standards["manual_policy"]["when_unavailable"]
    assert post(client, "/api/chat/send", {}).status_code == 404
    assert post(client, "/api/action/confirm", {}).status_code == 404


def test_multiple_services_survive_new_connection_and_have_no_fake_ai(client):
    identify(client)
    first = create(client)
    second = create(client, "需要查阅污水箱的清洁说明")
    assert first["service_ref"] != second["service_ref"]
    assert all(m["role"] != "ai" for m in first["messages"])
    engine = __import__("app.db", fromlist=["engine"]).engine
    engine.dispose()
    fresh = TestClient(app)
    fresh.cookies.update(client.cookies)
    rows = fresh.get("/api/services").json()
    assert {r["service_ref"] for r in rows} == {first["service_ref"], second["service_ref"]}
    assert fresh.get(f"/api/services/{first['service_ref']}").json()["messages"]


def test_idempotency_replay_and_payload_conflict(client):
    identify(client)
    key = str(uuid4())
    first = create(client, key=key)
    assert create(client, key=key)["service_ref"] == first["service_ref"]
    response = post(client, "/api/services", {"content": "different"}, key)
    assert response.status_code == 409
    assert len(client.get("/api/services").json()) == 1


def test_auth_csrf_scope_and_role_boundaries(client):
    visitor = identify(client, "visitor")
    assert visitor["role"] == "visitor"
    assert post(client, "/api/services", {"content": "访客不能建单"}).status_code == 401
    assert client.get("/api/services").status_code == 401
    identify(client, "buyer")
    service = create(client)
    assert (
        client.post(
            "/api/services",
            json={"content": "无校验请求"},
            headers={"X-CSRF-Token": ""},
        ).status_code
        == 403
    )
    other = TestClient(app)
    identify(other, "buyer")
    ref = service["service_ref"]
    assert other.get(f"/api/services/{ref}").status_code == 404
    assert other.get("/api/staff/services").status_code == 403
    elevated = post(
        other,
        "/api/auth/register",
        {
            "email": "bad@example.test",
            "password": "test-pass-12345",
            "role": "seller",
        },
    )
    assert elevated.status_code == 422
    post(client, "/api/account/logout")
    assert client.get(f"/api/services/{ref}").status_code == 401

    staff = TestClient(app)
    identify(staff, "seller")
    assert post(staff, "/api/services", {"content": "工作人员不能代买家建单"}).status_code == 403


def test_takeover_versions_private_notes_and_lease_expiry(client):
    identify(client)
    service = create(client)
    ref = service["service_ref"]
    staff = TestClient(app)
    identify(staff, "seller")
    other = TestClient(app)
    identify(other, "seller")
    assert act(client, service, "takeover").status_code == 403
    service = act(staff, service, "takeover").json()
    assert act(other, service, "takeover").status_code == 409
    service = act(staff, service, "note", text="PRIVATE_ONLY").json()
    assert "PRIVATE_ONLY" in str(service)
    assert "PRIVATE_ONLY" not in client.get(f"/api/services/{ref}").text
    reply = {"content": "请确认滤网是否已干燥", "expected_version": service["version"]}
    assert post(other, f"/api/services/{ref}/messages", reply).status_code == 409
    sent = post(staff, f"/api/services/{ref}/messages", reply).json()
    assert sent["messages"][-1]["role"] == "human"
    buyer_summary = client.get("/api/services").json()[0]
    assert buyer_summary["latest_reply"] == "请确认滤网是否已干燥"
    assert post(staff, f"/api/services/{ref}/messages", reply).status_code == 409
    with SessionLocal.begin() as db:
        s = db.scalar(select(Service).where(Service.service_ref == ref))
        s.lease_until = now() - timedelta(seconds=1)
    assert (
        post(
            staff,
            f"/api/services/{ref}/messages",
            {
                **reply,
                "expected_version": sent["version"],
            },
        ).status_code
        == 409
    )


def test_staff_queue_projects_current_user_ownership_and_expired_lease(client):
    identify(client)
    service = create(client)
    ref = service["service_ref"]
    with SessionLocal.begin() as db:
        row = db.scalar(select(Service).where(Service.service_ref == ref))
        row.handoff = True
        row.handoff_status = "queued"
        row.status = "waiting_human"
        row.assignee = None
        row.lease_until = None

    staff_a = TestClient(app)
    identify(staff_a, "seller", "staff-a@example.test")
    staff_b = TestClient(app)
    identify(staff_b, "seller", "staff-b@example.test")

    waiting = staff_a.get("/api/staff/services").json()[0]
    assert waiting["queue_status"] == "waiting"
    assert waiting["owned_by_me"] is False
    assert waiting["lease_active"] is False

    response = act(staff_a, service, "takeover")
    assert response.status_code == 200
    owned_by_a = staff_a.get("/api/staff/services").json()[0]
    seen_by_b = staff_b.get("/api/staff/services").json()[0]
    assert owned_by_a["queue_status"] == "owned_by_me"
    assert owned_by_a["owned_by_me"] is True
    assert owned_by_a["lease_active"] is True
    assert seen_by_b["queue_status"] == "owned_by_other"
    assert seen_by_b["owned_by_me"] is False
    assert seen_by_b["lease_active"] is True

    with SessionLocal.begin() as db:
        row = db.scalar(select(Service).where(Service.service_ref == ref))
        row.lease_until = now() - timedelta(seconds=1)
        work_item = db.scalar(
            select(StaffWorkItem).where(StaffWorkItem.session_id == row.id)
        )
        work_item.lease_until = row.lease_until
    expired = staff_a.get("/api/staff/services").json()[0]
    assert expired["queue_status"] == "waiting"
    assert expired["owned_by_me"] is False
    assert expired["lease_active"] is False


def test_proposal_confirmation_cannot_fabricate_external_completion(client):
    identify(client)
    service = create(client)
    staff = TestClient(app)
    identify(staff, "seller")
    service = act(staff, service, "takeover").json()
    ref = service["service_ref"]
    service = post(
        staff,
        f"/api/services/{ref}/proposals",
        {
            "expected_version": service["version"],
            "kind": "repair",
            "title": "核实后申请寄修",
            "detail": "确认购买凭证和故障情况后，由工作人员联系外部维修系统。",
        },
    ).json()
    assert act(client, service, "close").status_code == 409
    task = service["tasks"][0]
    service = act(client, service, "confirm", task_id=task["id"]).json()
    assert service["tasks"][0]["status"] == "in_progress"
    assert service["tasks"][0]["phase"] == "waiting_external"
    assert "TKT-" not in str(service)
    assert (
        act(staff, service, "resolve_task", task_id=task["id"], text="随便填个回执").status_code
        == 409
    )
    service = act(client, service, "cancel_task", task_id=task["id"]).json()
    assert act(client, service, "close").status_code == 409
    service = act(staff, service, "release").json()
    service = act(client, service, "close").json()
    assert service["status"] == "closed"
    assert (
        post(
            client,
            f"/api/services/{ref}/messages",
            {
                "content": "closed",
                "expected_version": service["version"],
            },
        ).status_code
        == 409
    )
    assert act(client, service, "rate", rating=5).json()["rating"] == 5


def test_satisfaction_invitation_cannot_bypass_pending_task(client):
    identify(client)
    service = create(client)
    with SessionLocal.begin() as db:
        stored = db.scalar(
            select(Service).where(Service.service_ref == service["service_ref"])
        )
        job = db.scalar(select(Job).where(Job.session_id == stored.id))
        job.state = "completed"
        stored.automation_outcome = "resolved"
        invitation = ensure_satisfaction_invitation(stored)
        db.add(
            Task(
                session_id=stored.id,
                kind="after_sales",
                title="等待外部办理",
                detail="已登记，尚未履约",
                status="in_progress",
                state={"phase": "waiting_external"},
            )
        )

    body = {
        "expected_version": service["version"],
        "invitation_id": invitation["id"],
        "score": 5,
        "nps_score": "promoter",
    }
    assert act(client, service, "close").status_code == 409
    response = post(
        client,
        f"/api/services/{service['service_ref']}/satisfaction",
        body,
    )
    assert response.status_code == 409
    current = client.get(f"/api/services/{service['service_ref']}").json()
    assert current["status"] != "closed"
    assert current["rating"] is None

    with SessionLocal.begin() as db:
        task = db.scalar(select(Task))
        task.status = "completed"
        task.state = {**task.state, "phase": "completed"}
        task.resolution = "外部完成结果已核验"
    completed = post(
        client,
        f"/api/services/{service['service_ref']}/satisfaction",
        body,
    ).json()
    assert completed["status"] == "closed"
    assert completed["conversation_status"] == "closed"
    assert completed["rating"] == 5
    assert (
        post(
            client,
            f"/api/services/{service['service_ref']}/satisfaction",
            {**body, "expected_version": completed["version"]},
        ).status_code
        == 409
    )


def test_satisfaction_requires_issued_invitation(client):
    identify(client)
    service = create(client)
    response = post(
        client,
        f"/api/services/{service['service_ref']}/satisfaction",
        {
            "expected_version": service["version"],
            "invitation_id": "not-issued",
            "score": 4,
            "nps_score": "promoter",
        },
    )
    assert response.status_code == 409
    assert client.get(f"/api/services/{service['service_ref']}").json()["status"] != "closed"


def test_real_upload_content_validation_and_download_authorization(client):
    identify(client)
    service = create(client)
    path = f"/api/services/{service['service_ref']}/attachments"
    bad = client.post(path, files={"file": ("x.png", b"not image", "image/png")})
    assert bad.status_code == 415
    content = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(content, format="PNG")
    data = content.getvalue()
    broken = bytearray(data)
    broken[-5] ^= 0xFF
    assert (
        client.post(path, files={"file": ("corrupt.png", bytes(broken), "image/png")}).status_code
        == 415
    )
    upload_key = str(uuid4())
    response = client.post(
        path,
        files={"file": ("evidence.png", data, "image/png")},
        headers={"Idempotency-Key": upload_key},
    )
    assert response.status_code == 200, response.text
    attachment = response.json()["attachments"][0]
    assert client.get(attachment["url"]).content == data
    other = TestClient(app)
    identify(other)
    assert other.get(attachment["url"]).status_code == 404
    engine = __import__("app.db", fromlist=["engine"]).engine
    engine.dispose()
    assert client.get(attachment["url"]).content == data
    service = response.json()
    stopped = post(
        client,
        f"/api/services/{service['service_ref']}/cancel-run",
        {
            "expected_version": service["version"],
            "run_id": service["run"]["run_id"],
            "expected_run_version": service["run"]["run_version"],
        },
    )
    assert stopped.status_code == 200
    closed = act(client, stopped.json(), "close")
    assert closed.status_code == 200
    replay = client.post(
        path,
        files={"file": ("evidence.png", data, "image/png")},
        headers={"Idempotency-Key": upload_key},
    )
    assert replay.status_code == 200
    assert len(replay.json()["attachments"]) == 1


def test_product_identification_upload_is_reused_as_owner_bound_attachment(
    client, monkeypatch
):
    identify(client)
    content = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(content, format="PNG")
    data = content.getvalue()

    async def fake_identify(paths, extra_text=""):
        assert [path.read_bytes() for path in paths] == [data]
        return {
            "status": "none",
            "candidates": [],
            "observed_text": None,
            "product_category": None,
        }

    monkeypatch.setattr("app.api.live.identify_products", fake_identify)
    response = client.post(
        "/api/products/identify",
        files={"files": ("evidence.png", data, "image/png")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    staged = response.json()["uploads"]
    assert len(staged) == 1
    assert staged[0]["name"] == "evidence.png"
    assert "path" not in staged[0]

    # A supplement-only retry reuses the staged bytes instead of uploading again.
    retry = client.post(
        "/api/products/identify",
        data={"upload_tokens": staged[0]["token"], "extra_text": "T2080"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["uploads"] == staged

    outsider = TestClient(app)
    identify(outsider)
    outsider_service = post(
        outsider,
        "/api/services",
        {"content": "外部账号服务", "defer_analysis": True},
    ).json()
    denied = post(
        outsider,
        f"/api/services/{outsider_service['service_ref']}/attachments/staged",
        {"token": staged[0]["token"]},
    )
    assert denied.status_code == 404

    service = post(
        client,
        "/api/services",
        {"content": "图片中的设备损坏", "defer_analysis": True},
    ).json()
    promoted = post(
        client,
        f"/api/services/{service['service_ref']}/attachments/staged",
        {"token": staged[0]["token"]},
    )
    assert promoted.status_code == 200, promoted.text
    attachment = promoted.json()["attachments"][0]
    assert client.get(attachment["url"]).content == data

    second_service = post(
        client,
        "/api/services",
        {"content": "另一项图片问题", "defer_analysis": True},
    ).json()
    consumed = post(
        client,
        f"/api/services/{second_service['service_ref']}/attachments/staged",
        {"token": staged[0]["token"]},
    )
    assert consumed.status_code == 404


def test_fault_video_upload_accepts_decodable_mp4_and_rejects_fake_files(client, tmp_path):
    identify(client)
    service = create(client)
    path = f"/api/v1/services/{service['service_ref']}/attachments"
    fake = client.post(
        path,
        files={"file": ("fake.mp4", b"not a video", "video/mp4")},
    )
    assert fake.status_code == 415
    video_path = tmp_path / "fault.mp4"
    subprocess.run(
        [
            ffmpeg_executable(),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x64:d=1",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-y",
            str(video_path),
        ],
        check=True,
    )
    data = video_path.read_bytes()
    response = client.post(
        path,
        files={"file": ("fault.mp4", data, "video/mp4")},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    attachment = response.json()["attachments"][0]
    assert attachment["mime"] == "video/mp4"
    assert client.get(attachment["url"]).content == data


def test_real_retrieval_uses_indexed_text(client):
    assert tokens("污⽔滤⽹") == tokens("污水滤网")
    source()
    response = client.get("/api/resources?q=滤网").json()
    assert response["passages"][0]["page"] == 1
    assert "干燥" in response["passages"][0]["content"]
    assert client.get("/api/resources?q=不存在火星功能").json()["passages"] == []
    identify(client)
    service = create(client, "怎么清洁滤网？")
    assert service["messages"][-1]["citations"][0]["sha256"] == "a" * 64


def test_product_catalog_detail_and_verified_local_image(client, tmp_path, monkeypatch):
    product_id = "a085g00000GjKGLAA3"
    profile_path = tmp_path / "products.json"
    resource_path = tmp_path / "resources.json"
    image_dir = tmp_path / "product_images"
    image_dir.mkdir()
    image_stream = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(image_stream, format="PNG")
    image_data = image_stream.getvalue()
    image_path = image_dir / f"{product_id}.png"
    image_path.write_bytes(image_data)
    profile_path.write_text(
        json.dumps(
            [
                {
                    "product_id": product_id,
                    "product_name": "eufy S1 Pro",
                    "model_number": "T2080",
                    "brand": "Eufy",
                    "first_category": "Camera",
                    "second_category": "Indoor",
                    "category_path": ["Camera", "Indoor"],
                    "image_urls": ["https://support.eufy.com/product.png"],
                    "images": [
                        {
                            "product_id": product_id,
                            "position": 1,
                            "relative_path": (
                                f"product_images/{product_id}.png"
                            ),
                            "media_type": "image/png",
                            "bytes": len(image_data),
                            "sha256": hashlib.sha256(image_data).hexdigest(),
                            "width": 8,
                            "height": 8,
                        }
                    ],
                    "support_resource_ids": {
                        "downloads": ["official-download"],
                        "articles": ["official-article"],
                        "videos": ["official-video"],
                    },
                    "support_counts": {"downloads": 1, "articles": 1, "videos": 1},
                    "field_availability": {"images": "published"},
                },
                {
                    "product_id": "no-local-image",
                    "product_name": "No Image Product",
                    "model_number": "T0000",
                    "images": [],
                },
            ]
        ),
        encoding="utf-8",
    )
    resource_path.write_text(
        json.dumps(
            [
                {
                    "resource_id": "official-download",
                    "resource_type": "download",
                    "title": "S1 Pro Quick Start Guide",
                    "source_url": "https://service.eufy.com/manual",
                    "download_url": "https://download.eufy.com/s1-pro.pdf",
                    "manual_language": "en_US",
                    "product_ids": [product_id],
                },
                {
                    "resource_id": "official-article",
                    "resource_type": "article",
                    "title": "Official Test Article",
                    "source_url": "https://service.eufy.com/article-description/test",
                    "product_ids": [product_id],
                },
                {
                    "resource_id": "official-video",
                    "resource_type": "video",
                    "title": "How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi",
                    "source_url": "https://service.eufy.com/article-description/connect",
                    "video_url": "https://www.youtube.com/embed/example",
                    "thumbnail_url": "https://img.youtube.com/example.jpg",
                    "language": "en_US",
                    "product_ids": [product_id],
                },
            ]
        ),
        encoding="utf-8",
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "product_catalog_path", str(profile_path))
    monkeypatch.setattr(settings, "product_resource_path", str(resource_path))
    monkeypatch.setattr(settings, "product_asset_root", str(tmp_path))
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="rag-manual",
                title="RAG S1 Pro Manual",
                url="https://legacy.example/manual",
                kind="manual",
                source_layer="official",
                source_record_id="official-download",
                product_ids=[product_id],
                product_numbers=["T2080"],
            )
        )

    listing = client.get("/api/products?q=T2080").json()
    assert listing["total"] == 1
    assert listing["products"][0]["image_url"].endswith(
        f"/products/{product_id}/image"
    )
    detail = client.get("/api/products/T2080").json()
    assert detail["product_name"] == "eufy S1 Pro"
    assert detail["resources"][0]["title"] == "S1 Pro Quick Start Guide"
    assert detail["resources"][0]["url"] == "https://download.eufy.com/s1-pro.pdf"
    assert detail["resources"][0]["source_url"] == "https://service.eufy.com/manual"
    assert detail["resources"][0]["download_url"] == "https://download.eufy.com/s1-pro.pdf"
    assert detail["resources"][1]["title"] == "Official Test Article"
    assert detail["resources"][1]["indexed"] is False
    assert detail["resources"][2]["kind"] == "video"
    assert detail["resources"][2]["video_url"] == (
        "https://www.youtube.com/embed/example"
    )
    assert detail["resources"][2]["thumbnail_url"] == (
        "https://img.youtube.com/example.jpg"
    )
    assert detail["resources"][2]["url"] == (
        "https://service.eufy.com/article-description/connect"
    )
    resource_search = client.get("/api/resources?q=T2080").json()
    assert {item["title"] for item in resource_search["resources"]} == {
        "S1 Pro Quick Start Guide",
        "Official Test Article",
        "How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi",
    }
    assert all(item["indexed"] is False for item in resource_search["resources"])
    article_search = client.get("/api/resources?q=Official&kind=article").json()
    assert [item["title"] for item in article_search["resources"]] == [
        "Official Test Article"
    ]
    rag_document = client.get("/api/resources?q=RAG").json()["documents"][0]
    assert rag_document["source_url"] == "https://service.eufy.com/manual"
    assert rag_document["download_url"] == "https://download.eufy.com/s1-pro.pdf"
    assert rag_document["url"] == "https://download.eufy.com/s1-pro.pdf"
    assert rag_document["official"] is True
    assert client.get("/api/products/not-a-product").status_code == 404

    first = client.get("/api/products/T2080/image")
    second = client.get(f"/api/products/{product_id}/image")
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/png"
    assert second.content == first.content
    no_image = client.get("/api/products/T0000").json()
    assert no_image["image_url"] is None
    assert client.get("/api/products/T0000/image").status_code == 404

    identify(client)
    created = post(
        client,
        "/api/services",
        {
            "content": "How do I connect this product to Wi-Fi?",
            "product_id": product_id,
        },
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload["product"] == "eufy S1 Pro · T2080"
    recommended = payload["messages"][-1]["citations"]
    assert any(item["kind"] == "manual" and item["download_url"] for item in recommended)
    assert any(item["kind"] == "video" and item["video_url"] for item in recommended)
    with SessionLocal() as db:
        service = db.scalar(select(Service))
        context = service.agent_state["product_context"]
        assert context["product_id"] == product_id
        assert context["pn"] == "T2080"
        assert len(context["profile_version"]) == 64
        product_fact = facts(db, service)["product"]
        assert product_fact.value == {"value": "T2080"}
        assert product_fact.sources[-1]["kind"] == "controlled_catalog"
        assert product_fact.confidence_bps == 10000

    arbitrary = post(
        client,
        "/api/services",
        {"content": "arbitrary product", "product": "client supplied product"},
    )
    assert arbitrary.status_code == 422


def test_real_s1_pro_detail_exposes_competition_product_resources(client):
    detail = client.get("/api/products/T2080").json()
    by_title = {item["title"]: item for item in detail["resources"]}

    assert detail["product_id"] == "a085g00000GjKGLAA3"
    assert {
        "eufy S1 Pro User Guide (T2080)",
        "eufy S1 Pro 取扱説明書 (T2080)",
        "eufy S1 Pro Benutzerhandbuch (T2080)",
        "S1 Pro Quick Start Guide",
        "eufy S1 Pro 用户指南 (T2080)",
        "eufy S1 Pro Guide de l'utilisateur (T2080)",
    }.issubset(by_title)
    expected_videos = {
        "How to Control eufy Robot Vacuum Omni S1 Pro via the eufy Clean App",
        "eufy Robot Vacuum Omni S1 Pro Cleaning and Maintenance",
        "How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi",
        "eufy Robot Vacuum Omni S1 Pro Unboxing and Quick Start Guide",
        "eufy Robot Vacuum Omni S1 Pro Multi-Floor Usage Guide",
        "eufy Robot Vacuum Omni S1 Pro How to Replace the Battery",
    }
    assert expected_videos.issubset(by_title)
    for title in expected_videos:
        video = by_title[title]
        assert video["kind"] == "video"
        assert video["source_url"].startswith("https://service.eufy.com/")
        assert video["video_url"].startswith("https://www.youtube.com/embed/")
        assert video["url"] == video["source_url"]
        assert video["official"] is True
        assert video["indexed"] is False


def test_knowledge_gates_real_metrics_and_rollback(client):
    source()
    identify(client, "seller", email="knowledge-creator@example.test")
    reviewer = TestClient(app)
    identify(reviewer, "seller", email="knowledge-reviewer@example.test")
    publisher = TestClient(app)
    identify(publisher, "seller", email="knowledge-publisher@example.test")
    body = {
        "title": "滤网清洁",
        "answer": "清洁滤网之后，请等待完全干燥再重新安装。",
        "conditions": "S1 Pro T2080 日常维护",
        "source_ids": ["official-manual"],
    }
    item = post(client, "/api/staff/knowledge", body).json()
    path = f"/api/staff/knowledge/{item['id']}"
    assert (
        post(
            client,
            path,
            {
                "action": "publish",
                "expected_version": item["version"],
                "reason": "跳过检查",
            },
        ).status_code
        == 409
    )
    response = post(
        client,
        path,
        {
            "action": "submit",
            "expected_version": item["version"],
            "reason": "确认许可与脱敏结果",
            "rights_confirmed": True,
            "redaction_confirmed": True,
        },
    )
    assert response.status_code == 200, response.text
    item = response.json()
    for actor, action in [(reviewer, "review"), (reviewer, "check"), (publisher, "publish")]:
        response = post(
            actor,
            path,
            {
                "action": action,
                "expected_version": item["version"],
                "reason": "已核实来源与适用条件",
            },
        )
        assert response.status_code == 200, response.text
        item = response.json()
    assert publisher.get("/api/staff/metrics").json()["knowledge_published"] == 1
    assert any(
        p["id"] == item["id"]
        for p in publisher.get("/api/resources?q=滤网").json()["passages"]
    )
    post(
        publisher,
        path,
        {
            "action": "rollback",
            "expected_version": item["version"],
            "reason": "修订适用条件",
        },
    )
    assert publisher.get("/api/staff/metrics").json()["knowledge_published"] == 0
    assert all(
        p["id"] != item["id"]
        for p in publisher.get("/api/resources?q=滤网").json()["passages"]
    )


def test_knowledge_privacy_pattern_blocks_publication(client):
    source()
    identify(client, "seller", email="privacy-creator@example.test")
    reviewer = TestClient(app)
    identify(reviewer, "seller", email="privacy-reviewer@example.test")
    item = post(
        client,
        "/api/staff/knowledge",
        {
            "title": "含个人信息",
            "answer": "联系私人邮箱 person@example.com 处理当前问题",
            "conditions": "S1 Pro T2080",
            "source_ids": ["official-manual"],
        },
    ).json()
    path = f"/api/staff/knowledge/{item['id']}"
    item = post(
        client,
        path,
        {
            "action": "submit",
            "expected_version": item["version"],
            "reason": "确认使用许可与脱敏结果",
            "rights_confirmed": True,
            "redaction_confirmed": True,
        },
    ).json()
    item = post(
        reviewer,
        path,
        {
            "action": "review",
            "expected_version": item["version"],
            "reason": "检查隐私门禁",
        },
    ).json()
    assert (
        post(
            reviewer,
            path,
            {
                "action": "check",
                "expected_version": item["version"],
                "reason": "检查隐私门禁",
            },
        ).status_code
        == 409
    )
    item = reviewer.get("/api/staff/knowledge").json()[0]
    assert item["checks"]["privacy_pattern_check"] is False
    assert item["state"] == "review"


def test_pending_model_job_cannot_reply_after_handoff(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "test-only")
    monkeypatch.setattr(settings, "llm_model", "test-only")
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:1")
    monkeypatch.setattr(settings, "llm_timeout", 0.1)
    identify(client)
    service = create(client)
    service = act(client, service, "handoff").json()
    before = len(service["messages"])
    assert asyncio.run(run_one()) is False
    after = client.get(f"/api/services/{service['service_ref']}").json()
    assert len(after["messages"]) == before
    with SessionLocal() as db:
        assert db.scalar(select(Job)).state == "superseded"
