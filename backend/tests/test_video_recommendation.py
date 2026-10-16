import json

import pytest

from app.config import get_settings
from app.video_recommendation import (
    installation_preference_unclear,
    is_installation_service_request,
    recommend_official_documents,
    recommend_official_videos,
)

S1_PRO_PRODUCT_ID = "a085g00000GjKGLAA3"


@pytest.mark.parametrize(
    ("query", "expected_title"),
    [
        (
            "S1 Pro 怎么连接 Wi-Fi？",
            "How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi",
        ),
        (
            "怎么用 App 控制扫地机器人？",
            "How to Control eufy Robot Vacuum Omni S1 Pro via the eufy Clean App",
        ),
        (
            "怎么清洁维护？",
            "eufy Robot Vacuum Omni S1 Pro Cleaning and Maintenance",
        ),
        (
            "怎么更换电池？",
            "eufy Robot Vacuum Omni S1 Pro How to Replace the Battery",
        ),
        (
            "多楼层怎么使用？",
            "eufy Robot Vacuum Omni S1 Pro Multi-Floor Usage Guide",
        ),
    ],
)
def test_s1_pro_task_matching_uses_competition_product(query, expected_title):
    result = recommend_official_videos(S1_PRO_PRODUCT_ID, query)

    assert result[0]["title"] == expected_title
    assert result[0]["kind"] == "video"
    assert result[0]["product_ids"] == [S1_PRO_PRODUCT_ID]
    assert result[0]["source_url"].startswith("https://service.eufy.com/")
    assert result[0]["video_url"].startswith("https://www.youtube.com/embed/")
    assert result[0]["thumbnail_url"].startswith("https://img.youtube.com/")
    assert result[0]["official"] is True
    assert result[0]["page"] is None
    assert result[0]["content"] == ""


def test_cleaning_recommendations_do_not_treat_eufy_clean_app_as_maintenance():
    result = recommend_official_videos(S1_PRO_PRODUCT_ID, "怎么清洁维护？", limit=8)

    assert result
    assert all("Control" not in item["title"] for item in result)


def test_s1_pro_installation_prefers_installation_then_quick_start():
    result = recommend_official_videos(S1_PRO_PRODUCT_ID, "我不会安装")

    assert "Installation" in result[0]["title"]
    assert any("Quick Start Guide" in item["title"] for item in result)


def test_video_recommendation_requires_exact_confirmed_product_and_query():
    assert recommend_official_videos("", "连接 Wi-Fi") == []
    assert recommend_official_videos("T2080", "连接 Wi-Fi") == []
    assert recommend_official_videos("not-a-product", "连接 Wi-Fi") == []
    assert recommend_official_videos(S1_PRO_PRODUCT_ID, "") == []
    assert recommend_official_videos(S1_PRO_PRODUCT_ID, "查询保修") == []


def test_installation_service_request_never_recommends_tutorial():
    query = "我不想自己安装，可以找人装吗？"

    assert is_installation_service_request(query) is True
    assert recommend_official_videos(S1_PRO_PRODUCT_ID, query) == []
    assert recommend_official_documents(S1_PRO_PRODUCT_ID, query) == []


def test_bare_installation_request_requires_one_preference_question():
    assert installation_preference_unclear("T2080 安装") is True
    assert installation_preference_unclear("T2080 怎么安装") is False
    assert installation_preference_unclear("T2080 我不会安装") is False
    assert installation_preference_unclear("T2080 我想找人安装") is False


def test_video_sorting_is_stable_and_never_crosses_products():
    first = recommend_official_videos(S1_PRO_PRODUCT_ID, "安装和快速开始", limit=8)
    second = recommend_official_videos(S1_PRO_PRODUCT_ID, "安装和快速开始", limit=8)

    assert first == second
    assert first
    assert all(item["product_ids"] == [S1_PRO_PRODUCT_ID] for item in first)


def test_s1_pro_documents_include_quick_start_and_official_manual():
    result = recommend_official_documents(
        S1_PRO_PRODUCT_ID,
        "安装和快速开始",
        limit=6,
    )

    assert result[0]["title"] == "S1 Pro Quick Start Guide"
    assert all(item["kind"] in {"manual", "article"} for item in result)
    assert all(item["url"] for item in result)
    assert all(item["official"] is True for item in result)


def test_missing_direct_urls_fall_back_without_raising(tmp_path, monkeypatch):
    profile_path = tmp_path / "products.json"
    resource_path = tmp_path / "resources.json"
    product_id = "competition-product"
    profile_path.write_text(
        json.dumps(
            [
                {
                    "product_id": product_id,
                    "product_name": "Competition Product",
                    "model_number": "T2080",
                    "support_resource_ids": {
                        "downloads": ["download"],
                        "articles": [],
                        "videos": ["video"],
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    resource_path.write_text(
        json.dumps(
            [
                {
                    "resource_id": "download",
                    "resource_type": "download",
                    "title": "Quick Start Guide",
                    "source_url": "https://service.eufy.com/manual",
                    "product_ids": [product_id],
                },
                {
                    "resource_id": "video",
                    "resource_type": "video",
                    "title": "Installation Guide",
                    "source_url": "https://service.eufy.com/video",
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

    document = recommend_official_documents(product_id, "快速开始")[0]
    video = recommend_official_videos(product_id, "安装")[0]

    assert document["url"] == document["source_url"]
    assert document["download_url"] is None
    assert video["url"] == video["source_url"]
    assert video["video_url"] is None
    assert video["thumbnail_url"] is None
