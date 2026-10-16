"""Controlled product scopes from text, context, confirmation, or broad vision routing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from app.catalog import CatalogUnavailable, find_product, product_profiles

ScopeStatus = Literal["exact_product", "category", "needs_category"]

VISUAL_CATEGORY_MIN_BPS = 6500
VISUAL_CATEGORY_MARGIN_BPS = 500


@dataclass(frozen=True)
class ProductScope:
    status: ScopeStatus
    categories: tuple[str, ...] = ()
    product_numbers: tuple[str, ...] = ()
    source: str = "missing"

    def prompt_payload(self) -> dict:
        return {
            "status": self.status,
            "categories": list(self.categories),
            "allowed_product_numbers": list(self.product_numbers),
            "source": self.source,
        }


# One user-facing phrase may intentionally map to several catalog categories.
# This keeps the first decision broad (for example, 摄像头) without opening the
# whole product catalog to the vision model.
CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "扫地机器人": ("RoboVac",),
    "扫地机": ("RoboVac",),
    "机器人吸尘器": ("RoboVac",),
    "robot vacuum": ("RoboVac",),
    "robovac": ("RoboVac",),
    "手持吸尘器": ("HomeVac",),
    "吸尘器": ("HomeVac", "WetVac"),
    "洗地机": ("WetVac",),
    "homevac": ("HomeVac",),
    "wetvac": ("WetVac",),
    "摄像头": ("Battery Camera", "Wired Cam", "Smart Floodlight", "PoE NVR"),
    "摄像机": ("Battery Camera", "Wired Cam", "Smart Floodlight", "PoE NVR"),
    "camera": ("Battery Camera", "Wired Cam", "Smart Floodlight", "PoE NVR"),
    "智能门铃": ("Video Doorbell",),
    "可视门铃": ("Video Doorbell",),
    "门铃": ("Video Doorbell",),
    "video doorbell": ("Video Doorbell",),
    "智能门锁": ("Smart Lock",),
    "门锁": ("Smart Lock",),
    "smart lock": ("Smart Lock",),
    "婴儿监视器": ("Baby Monitor",),
    "婴儿监控": ("Baby Monitor",),
    "baby monitor": ("Baby Monitor",),
    "吸奶器": ("Wearable Breast Pump",),
    "breast pump": ("Wearable Breast Pump",),
    "洗瓶机": ("Bottle Washer",),
    "奶瓶清洗机": ("Bottle Washer",),
    "bottle washer": ("Bottle Washer",),
    "割草机器人": ("Lawnbot",),
    "割草机": ("Lawnbot",),
    "lawnbot": ("Lawnbot",),
    "智能秤": ("Smart Health",),
    "体脂秤": ("Smart Health",),
    "体重秤": ("Smart Health",),
    "smart health": ("Smart Health",),
    "宠物饮水机": ("PetCare",),
    "宠物喂食器": ("PetCare",),
    "petcare": ("PetCare",),
    "追踪器": ("SmartTrack",),
    "定位器": ("SmartTrack",),
    "smarttrack": ("SmartTrack",),
    "智能灯": ("Brilliant Lights", "Wall Light Series", "Smart Floodlight"),
    "灯带": ("Brilliant Lights",),
    "壁灯": ("Wall Light Series",),
    "照明": ("Brilliant Lights", "Wall Light Series", "Smart Floodlight"),
    "安防系统": ("Security System", "Alarm System"),
    "报警系统": ("Alarm System",),
}


CATEGORY_LABELS = {
    "RoboVac": "扫地机器人",
    "HomeVac": "手持吸尘器",
    "WetVac": "洗地机",
    "Battery Camera": "无线安防摄像机",
    "Wired Cam": "有线/室内摄像机",
    "Smart Floodlight": "泛光灯摄像机",
    "PoE NVR": "PoE / NVR 安防设备",
    "Video Doorbell": "智能门铃",
    "Smart Lock": "智能门锁",
    "Baby Monitor": "婴儿监视器",
    "Wearable Breast Pump": "穿戴式吸奶器",
    "Bottle Washer": "洗瓶机",
    "Lawnbot": "割草机器人",
    "Smart Health": "智能健康设备",
    "PetCare": "宠物设备",
    "SmartTrack": "智能追踪器",
    "Brilliant Lights": "智能灯具",
    "Wall Light Series": "壁灯",
    "Security System": "安防系统",
    "Alarm System": "报警系统",
    "Accessories": "配件",
    "Smart Home": "智能家居设备",
    "Smart Display": "智能显示设备",
    "Smart Box": "智能盒子",
}


def _normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _contains(text: str, term: str) -> bool:
    if not term:
        return False
    if re.fullmatch(r"[a-z0-9 &/+-]+", term):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text))
    return term in text


def catalog_categories() -> tuple[str, ...]:
    try:
        categories = {
            str(item.get("first_category") or "").strip()
            for item in product_profiles()
            if item.get("first_category")
        }
    except CatalogUnavailable:
        categories = set(CATEGORY_LABELS)
    return tuple(sorted(item for item in categories if item))


def category_options() -> dict[str, str]:
    return {category: CATEGORY_LABELS.get(category, category) for category in catalog_categories()}


def category_for_product(product_number: str | None) -> str | None:
    if not product_number:
        return None
    try:
        product = find_product(product_number)
    except CatalogUnavailable:
        return None
    return str((product or {}).get("first_category") or "").strip() or None


def categories_from_text(content: str) -> tuple[str, ...]:
    text = _normalized(content)
    if not text:
        return ()
    matched: list[str] = []
    for phrase, categories in sorted(
        CATEGORY_ALIASES.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if _contains(text, _normalized(phrase)):
            matched.extend(categories)
    # Catalog category names are also valid user input even when no localized
    # alias has been added yet.
    for category in catalog_categories():
        if _contains(text, _normalized(category)):
            matched.append(category)
    available = set(catalog_categories())
    return tuple(dict.fromkeys(item for item in matched if item in available))


def products_in_categories(categories: Iterable[str]) -> tuple[str, ...]:
    allowed = {item for item in categories if item}
    if not allowed:
        return ()
    try:
        return tuple(
            dict.fromkeys(
                str(product.get("model_number") or "").strip().upper()
                for product in product_profiles()
                if product.get("model_number")
                and str(product.get("first_category") or "").strip() in allowed
            )
        )
    except CatalogUnavailable:
        return ()


def resolve_product_scope(
    content: str,
    *,
    resolved_product_number: str | None = None,
    context_product_number: str | None = None,
    confirmed_category: str | None = None,
    context_categories: Iterable[str] = (),
    candidate_categories: Iterable[str] = (),
) -> ProductScope:
    exact = resolved_product_number or context_product_number
    if exact:
        product_number = exact.strip().upper()
        category = category_for_product(product_number)
        return ProductScope(
            status="exact_product",
            categories=(category,) if category else (),
            product_numbers=(product_number,),
            source="explicit_text" if resolved_product_number else "service_context",
        )

    available = set(catalog_categories())
    if confirmed_category and confirmed_category in available:
        categories = (confirmed_category,)
        return ProductScope(
            status="category",
            categories=categories,
            product_numbers=products_in_categories(categories),
            source="user_confirmation",
        )

    text_categories = categories_from_text(content)
    if text_categories:
        return ProductScope(
            status="category",
            categories=text_categories,
            product_numbers=products_in_categories(text_categories),
            source="message_text",
        )

    prior_categories = tuple(
        dict.fromkeys(item for item in context_categories if item and item in available)
    )
    if prior_categories:
        return ProductScope(
            status="category",
            categories=prior_categories,
            product_numbers=products_in_categories(prior_categories),
            source="service_category_context",
        )

    candidates = tuple(
        dict.fromkeys(item for item in candidate_categories if item and item in available)
    )
    if len(candidates) == 1:
        return ProductScope(
            status="category",
            categories=candidates,
            product_numbers=products_in_categories(candidates),
            source="deterministic_candidates",
        )
    return ProductScope(status="needs_category")


def scope_from_visual_categories(
    candidates: Iterable[tuple[str, int]],
    *,
    min_confidence_bps: int = VISUAL_CATEGORY_MIN_BPS,
    min_margin_bps: int = VISUAL_CATEGORY_MARGIN_BPS,
) -> ProductScope:
    """Turn a bounded vision ranking into a category scope or safe fallback.

    Model scores are routing signals, not calibrated product evidence. An invalid,
    weak, or close result therefore keeps the user-facing category-card fallback.
    """

    available = set(catalog_categories())
    best_by_category: dict[str, int] = {}
    for category, confidence_bps in candidates:
        if category not in available:
            continue
        score = min(10000, max(0, int(confidence_bps)))
        best_by_category[category] = max(best_by_category.get(category, 0), score)
    ranked = sorted(best_by_category.items(), key=lambda item: (-item[1], item[0]))
    if not ranked or ranked[0][1] < min_confidence_bps:
        return ProductScope(status="needs_category", source="visual_category_ambiguous")
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    if ranked[0][1] - runner_up < min_margin_bps:
        return ProductScope(status="needs_category", source="visual_category_ambiguous")
    category = ranked[0][0]
    return ProductScope(
        status="category",
        categories=(category,),
        product_numbers=products_in_categories((category,)),
        source="visual_category_model",
    )


def compact_scope_catalog(
    scope: ProductScope,
    product_numbers: Iterable[str] | None = None,
) -> list[dict[str, str | None]]:
    requested = (
        tuple(item.strip().upper() for item in product_numbers if item)
        if product_numbers is not None
        else scope.product_numbers
    )
    if not requested:
        return []
    allowed = set(scope.product_numbers) & set(requested)
    try:
        return [
            {
                "product_id": str(product.get("product_id") or "") or None,
                "product_number": str(product.get("model_number") or "").strip().upper(),
                "product_name": str(product.get("product_name") or ""),
                "category": str(product.get("first_category") or "") or None,
                "subcategory": str(product.get("second_category") or "") or None,
            }
            for product in product_profiles()
            if str(product.get("model_number") or "").strip().upper() in allowed
        ]
    except CatalogUnavailable:
        return []
