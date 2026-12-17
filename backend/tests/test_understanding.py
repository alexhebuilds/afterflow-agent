import json
import os
from pathlib import Path

import pytest

from app.agent.domain import known_product, product_title
from app.agent.graph import local_understanding, normalize_request
from app.agent.understanding import (
    UnderstandingRulesUnavailable,
    analyze_text,
    resolve_routes,
)
from app.config import get_settings
from app.product_scope import resolve_product_scope, scope_from_visual_categories


@pytest.mark.parametrize(
    ("text", "product_number", "fault_type"),
    [
        ("扫地机器人 S1 Pro 回不了基站", "T2080", "navigation.return_to_base_failure"),
        ("吸奶器 S1Pro 充不上电", "T8D04", "power.charging_failure"),
        ("洗瓶机 S1 Pro 漏水", "T6010", "fluid.water_leak"),
        ("我的 X10 Prp 老是卡住", "T2351", "operation.repeated_stall"),
    ],
)
def test_product_disambiguation_and_fault_mapping(text, product_number, fault_type):
    result = analyze_text(text)
    assert result.product_resolution.status == "resolved"
    assert result.product_resolution.product_number == product_number
    assert fault_type in {item.fault_type for item in result.fault_candidates}


def _module3_regression_cases():
    fixture = Path(__file__).parent / "fixtures" / "module3_regression.jsonl"
    return [json.loads(line) for line in fixture.read_text(encoding="utf8").splitlines() if line.strip()]


@pytest.mark.parametrize("case", _module3_regression_cases(), ids=lambda case: case["id"])
def test_module3_regression_case(case):
    result = analyze_text(case["text"])
    expected_intents = set(case.get("expected_intents", []))
    actual_intents = {f"{item.intent}:{item.action}" for item in result.intents}
    assert actual_intents == expected_intents

    expected_status = case.get("expected_product_status")
    if expected_status:
        assert result.product_resolution.status == expected_status
    expected_product = case.get("expected_product_number")
    if expected_product:
        assert result.product_resolution.product_number == expected_product
    expected_candidates = case.get("expected_candidates")
    if expected_candidates:
        assert set(result.product_resolution.candidate_product_numbers) == set(expected_candidates)
    expected_faults = case.get("expected_faults")
    if expected_faults:
        actual_faults = {item.fault_type for item in result.fault_candidates}
        assert set(expected_faults) <= actual_faults

    route_context = case.get("route_context")
    expected_routes = case.get("expected_routes")
    if route_context and expected_routes:
        normalized = normalize_request(
            result,
            source_message_id=case["id"],
            content=case["text"],
            known={"country": route_context.get("country")},
            routing_context={
                "order_lookup_status": route_context.get("order_lookup_status", "not_checked"),
                "dealer_authorization": route_context.get("dealer_authorization", "not_checked"),
                "available_fields": set(route_context.get("available_fields", [])),
            },
        )
        actual_routes = {
            f"{route.intent}:{route.action}": {
                "route_id": route.route_id,
                "status": route.status,
                "region_id": route.region_id,
            }
            for route in normalized.route_decisions
        }
        assert actual_routes == expected_routes


def test_same_alias_requires_clarification_with_all_catalog_candidates():
    result = analyze_text("S1 Pro 坏了")
    assert result.product_resolution.status == "needs_clarification"
    assert set(result.product_resolution.candidate_product_numbers) == {
        "T2080",
        "T8D04",
        "T6010",
    }


@pytest.mark.parametrize(
    "text",
    [
        "T2080 怎么安装",
        "T2080 快速开始",
        "T2080 怎么连接 Wi-Fi",
        "T2080 怎么用 App 控制",
        "T2080 怎么更换电池",
        "T2080 多楼层怎么使用",
    ],
)
def test_official_resource_tasks_route_to_usage(text):
    result = local_understanding(text)

    assert any(item.intent == "usage" for item in result.intents)
    assert result.product_resolution.product_number == "T2080"


def test_installation_service_request_routes_to_human_not_tutorial():
    result = local_understanding("T2080 我不想自己安装，可以找人装吗？")

    assert result.human_requested is True
    assert any(item.intent == "human_request" for item in result.intents)


def test_multi_demand_ids_and_routes_are_independent():
    parsed = local_understanding("T2080 查保修和物流，我还想退款")
    normalized = normalize_request(
        parsed,
        source_message_id="message-1",
        content="T2080 查保修和物流，我还想退款",
        routing_context={
            "order_lookup_status": "found",
            "dealer_authorization": "not_checked",
            "available_fields": {"product", "order_ref", "order_access", "country"},
        },
        known={"country": "US"},
    )
    keys = {(item.intent, item.action) for item in normalized.intents}
    assert keys == {
        ("policy", "none"),
        ("logistics", "none"),
        ("after_sales", "refund"),
    }
    assert len({item.request_item_id for item in normalized.intents}) == 3
    assert {item.route_id for item in normalized.route_decisions} == {"system_order"}
    assert {item.region_id for item in normalized.route_decisions} == {"north_america"}


def test_same_intent_action_keeps_independent_request_items():
    parsed = local_understanding("T2080 两个独立房间都需要设置清洁计划")
    candidate = parsed.intents[0]
    parsed.intents = [
        candidate.model_copy(update={"key_fields": {"room": "living"}}),
        candidate.model_copy(update={"key_fields": {"room": "bedroom"}}),
    ]

    normalized = normalize_request(
        parsed,
        source_message_id="message-two-rooms",
        content="T2080 两个独立房间都需要设置清洁计划",
    )

    assert len(normalized.intents) == 2
    assert len({item.request_item_id for item in normalized.intents}) == 2
    assert [item.key_fields["room"] for item in normalized.intents] == [
        "living",
        "bedroom",
    ]


def test_route_boundaries_keep_not_found_separate_from_dealer_authorization():
    candidate = (
        analyze_text("T2080 我要退款")
        .intents[0]
        .model_copy(update={"request_item_id": "request-1"})
    )
    unknown = resolve_routes(
        [candidate],
        country="DE",
        order_lookup_status="not_found",
        dealer_authorization="unknown",
        available_fields={"product", "country"},
    )[0]
    authorized = resolve_routes(
        [candidate],
        country="DE",
        order_lookup_status="not_found",
        dealer_authorization="authorized",
        available_fields={"product", "country", "seller", "purchase_proof"},
    )[0]
    assert unknown.route_id == "dealer_evidence_required"
    assert unknown.status == "needs_input"
    assert authorized.route_id == "authorized_dealer"
    assert authorized.status == "routed"


def test_rules_hot_reload_and_invalid_config_fail_closed(tmp_path, monkeypatch):
    source = Path(get_settings().understanding_rules_path)
    if not source.is_absolute():
        source = Path(__file__).parents[1] / source
    payload = json.loads(source.read_text(encoding="utf-8"))
    target = tmp_path / "understanding_rules.json"
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "understanding_rules_path", str(target))

    assert analyze_text("地宝至尊无法回充").product_resolution.status == "no_match"
    payload["version"] = "hot-reload-test"
    payload["product_overrides"][0]["aliases"].append("地宝至尊")
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert analyze_text("地宝至尊无法回充").product_resolution.product_number == "T2080"

    target.write_text("{}", encoding="utf-8")
    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    with pytest.raises(UnderstandingRulesUnavailable):
        analyze_text("T2080")


def test_full_catalog_products_are_valid_business_products():
    assert known_product("T6010")
    assert product_title("T6010").endswith("T6010")


def test_explicit_full_catalog_pn_resolves_before_vision():
    result = analyze_text("T8400 摄像头没有画面")
    assert result.product_resolution.status == "resolved"
    assert result.product_resolution.product_number == "T8400"
    assert result.product_candidates[0].category == "Wired Cam"

    named = analyze_text("RoboVac 11S 充不上电")
    assert named.product_resolution.status == "resolved"
    assert named.product_resolution.product_number == "T2108"


def test_product_category_scope_is_determined_without_a_vision_call():
    robovac = resolve_product_scope("扫地机器人充不上电")
    assert robovac.status == "category"
    assert robovac.categories == ("RoboVac",)
    assert "T2080" in robovac.product_numbers

    camera = resolve_product_scope("摄像头离线了")
    assert camera.status == "category"
    assert set(camera.categories) == {
        "Battery Camera",
        "Wired Cam",
        "Smart Floodlight",
        "PoE NVR",
    }

    assert resolve_product_scope("指示灯闪烁").status == "needs_category"


def test_visual_category_scope_requires_a_clear_controlled_winner():
    resolved = scope_from_visual_categories([("RoboVac", 9100), ("HomeVac", 6200)])
    assert resolved.status == "category"
    assert resolved.categories == ("RoboVac",)
    assert resolved.source == "visual_category_model"
    assert "T2080" in resolved.product_numbers

    assert scope_from_visual_categories([("RoboVac", 6400)]).status == "needs_category"
    assert (
        scope_from_visual_categories([("RoboVac", 8000), ("HomeVac", 7700)]).status
        == "needs_category"
    )
    assert scope_from_visual_categories([("not-in-catalog", 9999)]).status == "needs_category"
