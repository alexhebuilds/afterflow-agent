import asyncio
from datetime import timedelta

from sqlalchemy import select
from test_api import create, identify

from app.db import CustomerPreference, SessionLocal, Task, now
from app.model import run_one


def test_preferences_buyer_lifecycle(client):
    identify(client, role="buyer")
    body = {"key": "language", "value": {"code": "zh"}, "consent": True}
    put = client.put("/api/v1/preferences", json=body, headers={"Idempotency-Key": "pref-1"})
    assert put.status_code == 200, put.text
    created = put.json()
    assert created["key"] == "language"
    assert created["value"] == {"code": "zh"}
    assert created["revoked"] is False

    listed = client.get("/api/v1/preferences").json()
    assert [item["key"] for item in listed] == ["language"]

    # TTL 滑动：读取后 expires_at 顺延。
    with SessionLocal() as db:
        item = db.scalar(select(CustomerPreference))
        assert item.expires_at > now() + timedelta(days=179)
        before = item.expires_at
        item.expires_at = now() + timedelta(days=1)
        db.commit()
    client.get("/api/v1/preferences")
    with SessionLocal() as db:
        item = db.scalar(select(CustomerPreference))
        assert item.expires_at > before

    deleted = client.delete("/api/v1/preferences/language")
    assert deleted.status_code == 200
    assert client.get("/api/v1/preferences").json() == []
    # 撤回后行保留可审计。
    with SessionLocal() as db:
        item = db.scalar(select(CustomerPreference))
        assert item is not None and item.revoked is True
    assert client.delete("/api/v1/preferences/language").status_code == 404


def test_preferences_visitor_and_consent_guards(client):
    identify(client, role="visitor")
    assert client.get("/api/v1/preferences").status_code == 403, "访客不能使用偏好记忆"
    put = client.put(
        "/api/v1/preferences",
        json={"key": "region", "value": {"country": "US"}, "consent": True},
        headers={"Idempotency-Key": "pref-visitor"},
    )
    assert put.status_code == 403
    identify(client, role="buyer")
    put = client.put(
        "/api/v1/preferences",
        json={"key": "region", "value": {"country": "US"}, "consent": False},
        headers={"Idempotency-Key": "pref-no-consent"},
    )
    assert put.status_code == 422, "未授权保存应拒绝"


def test_care_card_open_task_from_previous_service(client):
    identify(client)
    first = create(client, content="扫地机器人清洁后仍有异响")
    assert asyncio.run(run_one())
    with SessionLocal() as db:
        task = db.scalar(select(Task))
        assert task is not None and task.origin == "agent"

    second = create(client, content="你好")
    detail = client.get(f"/api/v1/services/{second['service_ref']}").json()
    card = detail.get("care_card")
    assert card is not None
    assert card["open_tasks"], "上一会话的未闭合任务应进入关怀卡"
    assert card["open_tasks"][0]["service_ref"] == first["service_ref"]
    assert card["open_tasks"][0]["title"]

    # 关怀语进入 greeting 回复且只引用卡内事实。
    # 测试环境无 LLM 配置，图回复按 model.py 约定落 role=system（线上为 ai）。
    assert asyncio.run(run_one())
    detail = client.get(f"/api/v1/services/{second['service_ref']}").json()
    replies = [m for m in detail["messages"] if m["role"] in {"ai", "system"}]
    assert replies, "greeting 应产生回复"
    assert "上次反馈" in replies[-1]["content"] or "还在处理中" in replies[-1]["content"]


def test_care_card_empty_for_first_service(client):
    identify(client)
    service = create(client, content="扫地机器人清洁后仍有异响")
    detail = client.get(f"/api/v1/services/{service['service_ref']}").json()
    card = detail.get("care_card")
    assert card == {"open_tasks": [], "recent_resolutions": [], "follow_ups": []}


def test_care_card_excludes_other_owners(client):
    identify(client)
    create(client, content="扫地机器人清洁后仍有异响")
    assert asyncio.run(run_one())

    # 新访客不应看到他人会话的关怀事实。
    client.cookies.clear()
    identify(client)
    service = create(client, content="你好")
    detail = client.get(f"/api/v1/services/{service['service_ref']}").json()
    card = detail.get("care_card")
    assert card["open_tasks"] == []
    assert card["follow_ups"] == []
