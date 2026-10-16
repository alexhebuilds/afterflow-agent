"""Deterministic official resource recommendations for a confirmed catalog product."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from app.catalog import find_product, product_resources, resource_dto

TASK_TERMS = {
    "installation": ("安装", "install", "installation"),
    "quick_start": (
        "快速开始",
        "入门",
        "quick start",
        "getting started",
    ),
    "unboxing": ("开箱", "unboxing"),
    "app_control": ("app", "应用", "控制", "control"),
    "wifi": (
        "配网",
        "联网",
        "wi-fi",
        "wifi",
        "wi fi",
        "pair",
        "pairing",
        "connect",
        "network",
    ),
    "cleaning": ("清洁", "维护", "clean", "cleaning", "maintenance"),
    "battery": (
        "电池",
        "更换电池",
        "battery",
        "replace battery",
        "replacement",
    ),
    "multi_floor": (
        "多楼层",
        "多层",
        "multi-floor",
        "multiple floors",
    ),
}

RELATED_TASKS = {
    "installation": {"installation": 4, "quick_start": 3, "unboxing": 2},
    "quick_start": {"quick_start": 4, "unboxing": 3, "installation": 2},
    "unboxing": {"unboxing": 4, "quick_start": 3},
    "app_control": {"app_control": 4},
    "wifi": {"wifi": 4},
    "cleaning": {"cleaning": 4},
    "battery": {"battery": 4},
    "multi_floor": {"multi_floor": 4},
}

INSTALLATION_SERVICE_TERMS = (
    "不想自己安装",
    "不想安装",
    "找人安装",
    "找人装",
    "上门安装",
    "安装服务",
    "帮我安装",
    "有人安装",
    "professional installation",
    "installation service",
    "have someone install",
    "do not want to install",
    "don't want to install",
)

SELF_GUIDED_TERMS = (
    "怎么",
    "如何",
    "不会",
    "自己",
    "教程",
    "指南",
    "快速开始",
    "开箱",
    "how",
    "guide",
    "tutorial",
    "quick start",
    "unboxing",
)


def _normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _contains_term(text: str, term: str) -> bool:
    normalized_text = _normalized(text)
    normalized_term = _normalized(term)
    if not normalized_term:
        return False
    if re.fullmatch(r"[a-z0-9 -]+", normalized_term):
        parts = [re.escape(part) for part in re.split(r"[ -]+", normalized_term) if part]
        pattern = r"(?<![a-z0-9])" + r"[-\s]*".join(parts) + r"(?![a-z0-9])"
        return re.search(pattern, normalized_text) is not None
    return normalized_term in normalized_text


def is_installation_service_request(query: str) -> bool:
    return any(_contains_term(query, term) for term in INSTALLATION_SERVICE_TERMS)


def installation_preference_unclear(query: str) -> bool:
    if is_installation_service_request(query):
        return False
    if not any(_contains_term(query, term) for term in TASK_TERMS["installation"]):
        return False
    return not any(_contains_term(query, term) for term in SELF_GUIDED_TERMS)


def _tasks(value: str, *, resource_title: bool = False) -> set[str]:
    tasks = {
        task
        for task, terms in TASK_TERMS.items()
        if any(_contains_term(value, term) for term in terms)
    }
    normalized = _normalized(value)
    if (
        resource_title
        and "eufy clean app" in normalized
        and not any(
            _contains_term(value, term)
            for term in ("清洁", "维护", "cleaning", "maintenance")
        )
    ):
        tasks.discard("cleaning")
    return tasks


def _strict_product(product_id: str) -> dict[str, Any] | None:
    normalized_id = _normalized(product_id)
    if not normalized_id:
        return None
    product = find_product(product_id)
    if not product or _normalized(str(product.get("product_id") or "")) != normalized_id:
        return None
    return product


def _product_resources(
    product: dict[str, Any],
    resource_types: set[str],
) -> list[dict[str, Any]]:
    product_id = str(product["product_id"])
    references = product.get("support_resource_ids") or {}
    keys = {
        "download": "downloads",
        "article": "articles",
        "video": "videos",
    }
    allowed_ids = {
        str(resource_id)
        for resource_type in resource_types
        for resource_id in references.get(keys[resource_type], [])
    }
    return [
        resource
        for resource_id, resource in product_resources().items()
        if resource_id in allowed_ids
        and str(resource.get("resource_type") or "") in resource_types
        and product_id in {
            str(item) for item in (resource.get("product_ids") or []) if item
        }
    ]


def _task_score(query_tasks: set[str], title: str) -> int:
    title_tasks = _tasks(title, resource_title=True)
    return max(
        (
            RELATED_TASKS[query_task].get(title_task, 0)
            for query_task in query_tasks
            for title_task in title_tasks
        ),
        default=0,
    )


def _query_overlap(query: str, title: str) -> int:
    query_tokens = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", _normalized(query)))
    title_text = _normalized(title)
    ignored = {
        "the",
        "and",
        "how",
        "to",
        "eufy",
        "robot",
        "vacuum",
        "omni",
        "s1",
        "pro",
        "怎么",
        "如何",
    }
    return sum(token not in ignored and token in title_text for token in query_tokens)


def _locale_score(language: str, locale: str) -> int:
    language_key = _normalized(language).replace("_", "-")
    locale_key = _normalized(locale).replace("_", "-")
    if not language_key or not locale_key:
        return 0
    if language_key == locale_key:
        return 2
    return int(language_key.split("-", 1)[0] == locale_key.split("-", 1)[0])


def _view_count(resource: dict[str, Any]) -> int:
    value = resource.get("view_count")
    return value if isinstance(value, int) and value >= 0 else 0


def _citation(resource: dict[str, Any]) -> dict[str, Any]:
    dto = resource_dto(resource)
    return {
        **dto,
        "document_id": dto["id"],
        "page": None,
        "content": "",
    }


def recommend_official_videos(
    product_id: str,
    query: str,
    locale: str = "zh-CN",
    limit: int = 3,
) -> list[dict]:
    if limit <= 0 or not query.strip() or is_installation_service_request(query):
        return []
    product = _strict_product(product_id)
    query_tasks = _tasks(query)
    if not product or not query_tasks:
        return []
    ranked = []
    for resource in _product_resources(product, {"video"}):
        title = str(resource.get("title") or "")
        task_score = _task_score(query_tasks, title)
        if task_score <= 0:
            continue
        language = str(
            resource.get("manual_language") or resource.get("language") or ""
        )
        ranked.append(
            (
                -task_score,
                -_query_overlap(query, title),
                -_locale_score(language, locale),
                -_view_count(resource),
                str(resource.get("resource_id") or ""),
                resource,
            )
        )
    ranked.sort(key=lambda item: item[:5])
    return [_citation(item[5]) for item in ranked[:limit]]


def recommend_official_documents(
    product_id: str,
    query: str,
    locale: str = "zh-CN",
    limit: int = 3,
) -> list[dict]:
    if limit <= 0 or not query.strip() or is_installation_service_request(query):
        return []
    product = _strict_product(product_id)
    query_tasks = _tasks(query)
    if not product or not query_tasks:
        return []
    direct = []
    fallback_manuals = []
    for resource in _product_resources(product, {"download", "article"}):
        title = str(resource.get("title") or "")
        title_tasks = _tasks(title, resource_title=True)
        if (
            "installation" in query_tasks
            and "app_control" in title_tasks
            and "app_control" not in query_tasks
        ):
            continue
        language = str(
            resource.get("manual_language") or resource.get("language") or ""
        )
        task_score = _task_score(query_tasks, title)
        overlap = _query_overlap(query, title)
        item = (
            -task_score,
            -overlap,
            -_locale_score(language, locale),
            -_view_count(resource),
            str(resource.get("resource_id") or ""),
            resource,
        )
        if task_score > 0 or overlap > 0:
            direct.append(item)
        elif resource.get("resource_type") == "download":
            fallback_manuals.append(item)
    direct.sort(key=lambda item: item[:5])
    fallback_manuals.sort(key=lambda item: item[2:5])
    selected = direct[:limit]
    selected_ids = {str(item[5].get("resource_id") or "") for item in selected}
    for item in fallback_manuals:
        if len(selected) >= limit:
            break
        if str(item[5].get("resource_id") or "") not in selected_ids:
            selected.append(item)
    return [_citation(item[5]) for item in selected]
