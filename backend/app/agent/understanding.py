"""Deterministic, hot-reloadable understanding and routing rules."""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from app.agent.schemas import (
    FaultCandidate,
    Intent,
    IntentCandidate,
    ProductCandidate,
    ProductResolution,
    RouteDecision,
    Strict,
    Understanding,
)
from app.catalog import CatalogUnavailable, product_profiles
from app.config import get_settings

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class UnderstandingRulesUnavailable(RuntimeError):
    pass


class Thresholds(Strict):
    product_candidate_bps: int = Field(ge=0, le=10000)
    product_auto_resolve_bps: int = Field(ge=0, le=10000)
    product_single_candidate_bps: int = Field(ge=0, le=10000)
    product_min_margin_bps: int = Field(ge=0, le=10000)
    product_fuzzy_ratio: float = Field(ge=0.5, le=1)


class ProductRule(Strict):
    product_number: str = Field(min_length=2, max_length=80)
    product_id: str | None = Field(default=None, max_length=160)
    product_name: str = Field(min_length=1, max_length=200)
    category: str = Field(default="", max_length=120)
    aliases: list[str] = Field(min_length=1, max_length=40)
    context_terms: list[str] = Field(default_factory=list, max_length=40)


class FaultRule(Strict):
    fault_type: str = Field(min_length=2, max_length=120)
    label: str = Field(min_length=1, max_length=120)
    aliases: list[str] = Field(min_length=1, max_length=40)


class IntentRule(Strict):
    intent: Intent
    action: Literal["none", "repair", "replenishment", "replacement", "refund"] = "none"
    priority: int = Field(ge=0, le=100)
    route_key: str = Field(min_length=1, max_length=80)
    phrases: list[str] = Field(default_factory=list, max_length=60)
    match_fault: bool = False


class RegionRule(Strict):
    region_id: str = Field(min_length=1, max_length=80)
    countries: list[str] = Field(min_length=1, max_length=100)
    warranty_policy_ref: str = Field(min_length=1, max_length=160)


class RouteWhen(Strict):
    order_lookup_status: list[
        Literal["found", "not_found", "error", "verification_required", "not_checked"]
    ] = Field(default_factory=list, max_length=5)
    dealer_authorization: list[
        Literal["authorized", "unauthorized", "ambiguous", "unknown", "not_checked"]
    ] = Field(default_factory=list, max_length=5)


class RouteRule(Strict):
    route_id: str = Field(min_length=1, max_length=80)
    priority: int = Field(ge=0, le=100)
    when: RouteWhen
    status: Literal["routed", "needs_input", "manual_review"]
    service_path: str = Field(min_length=1, max_length=120)
    reason_codes: list[str] = Field(default_factory=list, max_length=12)
    required_fields: list[str] = Field(default_factory=list, max_length=12)


class DefaultRoute(Strict):
    route_id: str = Field(min_length=1, max_length=80)
    status: Literal["routed", "needs_input", "manual_review"]
    service_path: str = Field(min_length=1, max_length=120)
    reason_codes: list[str] = Field(default_factory=list, max_length=12)
    required_fields: list[str] = Field(default_factory=list, max_length=12)


class UnderstandingRules(Strict):
    schema_version: Literal["understanding-rules.v1"]
    version: str = Field(min_length=1, max_length=80)
    thresholds: Thresholds
    product_overrides: list[ProductRule] = Field(min_length=1, max_length=500)
    fault_types: list[FaultRule] = Field(min_length=1, max_length=500)
    intent_rules: list[IntentRule] = Field(min_length=1, max_length=100)
    regions: list[RegionRule] = Field(default_factory=list, max_length=100)
    routing_policies: list[RouteRule] = Field(min_length=1, max_length=100)
    default_route: DefaultRoute

    @model_validator(mode="after")
    def unique_keys(self):
        groups = (
            ("product_number", [item.product_number.upper() for item in self.product_overrides]),
            ("fault_type", [item.fault_type for item in self.fault_types]),
            ("region_id", [item.region_id for item in self.regions]),
            ("route_id", [item.route_id for item in self.routing_policies]),
        )
        for label, values in groups:
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate {label}")
        return self


class UnderstandingSignals(Strict):
    rules_version: str
    intents: list[IntentCandidate]
    product_candidates: list[ProductCandidate]
    product_resolution: ProductResolution
    fault_candidates: list[FaultCandidate]


def _resolved(path_value: str) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else BACKEND_ROOT / path


@lru_cache(maxsize=8)
def _load_rules(path_value: str, modified_ns: int) -> UnderstandingRules:
    del modified_ns
    try:
        payload = json.loads(Path(path_value).read_text(encoding="utf-8"))
        return UnderstandingRules.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise UnderstandingRulesUnavailable(
            f"理解层规则不可用：{Path(path_value).name}"
        ) from exc


def get_understanding_rules() -> UnderstandingRules:
    path = _resolved(get_settings().understanding_rules_path)
    try:
        modified_ns = path.stat().st_mtime_ns
    except OSError as exc:
        raise UnderstandingRulesUnavailable(f"理解层规则不存在：{path}") from exc
    return _load_rules(str(path), modified_ns)


def _normalized(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def _compact(value: str) -> str:
    return re.sub(r"[\W_]+", "", _normalized(value), flags=re.UNICODE)


def _contains(text: str, term: str) -> bool:
    normalized_term = _normalized(term)
    compact_term = _compact(term)
    return bool(
        normalized_term
        and (
            normalized_term in text
            or (len(compact_term) >= 3 and compact_term in _compact(text))
        )
    )


def _best_fuzzy_ratio(text: str, term: str) -> float:
    source = _compact(text)
    target = _compact(term)
    if not source or not target:
        return 0
    if target in source:
        return 1
    lengths = range(max(2, len(target) - 2), min(len(source), len(target) + 2) + 1)
    return max(
        (
            SequenceMatcher(None, target, source[start : start + length]).ratio()
            for length in lengths
            for start in range(0, len(source) - length + 1)
        ),
        default=0,
    )


def _catalog_by_number() -> dict[str, dict]:
    try:
        return {
            str(item.get("model_number") or "").strip().upper(): item
            for item in product_profiles()
            if item.get("model_number")
        }
    except CatalogUnavailable:
        return {}


def _product_rules(rules: UnderstandingRules) -> list[ProductRule]:
    catalog = _catalog_by_number()
    merged = []
    configured_numbers = set()
    for configured in rules.product_overrides:
        profile = catalog.get(configured.product_number.upper(), {})
        configured_numbers.add(configured.product_number.upper())
        merged.append(
            configured.model_copy(
                update={
                    "product_number": configured.product_number.upper(),
                    "product_id": configured.product_id or profile.get("product_id"),
                    "product_name": configured.product_name
                    or profile.get("product_name")
                    or configured.product_number,
                    "category": configured.category
                    or profile.get("second_category")
                    or profile.get("first_category")
                    or "",
                }
            )
        )
    # Every controlled catalog PN is a deterministic exact-text signal. Full
    # catalog names are also admitted as aliases, while curated overrides keep
    # handling short/ambiguous marketing names such as "S1 Pro".
    for product_number, profile in catalog.items():
        if product_number in configured_numbers:
            continue
        product_name = str(profile.get("product_name") or product_number).strip()
        merged.append(
            ProductRule(
                product_number=product_number,
                product_id=str(profile.get("product_id") or "") or None,
                product_name=product_name,
                category=str(profile.get("first_category") or ""),
                # Exact catalog names are handled separately below. Keeping the
                # PN here prevents fuzzy matching a broad category word such as
                # "RoboVac" against dozens of product names.
                aliases=[product_number],
                # Catalog products resolve by explicit PN/name only. Broad
                # category terms (category_path) must not raise dozens of
                # candidates for a single generic word; curated overrides own
                # category-level clarification.
                context_terms=[],
            )
        )
    return merged


def _product_candidates(
    content: str, rules: UnderstandingRules
) -> tuple[list[ProductCandidate], ProductResolution]:
    text = _normalized(content)
    products = _product_rules(rules)
    alias_counts: dict[str, int] = {}
    for product in products:
        for alias in product.aliases:
            key = _compact(alias)
            alias_counts[key] = alias_counts.get(key, 0) + 1

    candidates = []
    explicit_numbers = set()
    for product in products:
        score = 0
        matched = []
        if re.search(
            rf"(?<![A-Z0-9]){re.escape(product.product_number)}(?![A-Z0-9])",
            unicodedata.normalize("NFKC", content).upper(),
        ):
            score = 10000
            explicit_numbers.add(product.product_number)
            matched.append(product.product_number)
        if _contains(text, product.product_name):
            score = max(score, 9200)
            matched.append(product.product_name)
        context_matches = [
            term for term in product.context_terms if _contains(text, term)
        ]
        for alias in product.aliases:
            if _contains(text, alias):
                alias_score = 7000 if alias_counts.get(_compact(alias), 0) > 1 else 9200
                score = max(score, alias_score)
                matched.append(alias)
            else:
                ratio = _best_fuzzy_ratio(text, alias)
                if ratio >= rules.thresholds.product_fuzzy_ratio:
                    score = max(score, int(ratio * 8200))
                    matched.append(alias)
        if score and context_matches:
            score = min(10000, score + 1800)
            matched.extend(context_matches)
        elif context_matches:
            # 大类词命中：以候选阈值分入围该类目所有型号，产品卡不再
            # 回退到无关产品（例如扫地机提问却给出吸奶器候选）。
            score = rules.thresholds.product_candidate_bps
            matched.extend(context_matches)
        if score < rules.thresholds.product_candidate_bps:
            continue
        candidates.append(
            ProductCandidate(
                product_number=product.product_number,
                product_id=product.product_id,
                product_name=product.product_name,
                category=product.category,
                confidence_bps=score,
                matched_terms=list(dict.fromkeys(matched))[:12],
            )
        )
    candidates.sort(key=lambda item: (-item.confidence_bps, item.product_number))
    top = candidates[0] if candidates else None
    margin = (
        top.confidence_bps - candidates[1].confidence_bps
        if top and len(candidates) > 1
        else top.confidence_bps if top else 0
    )
    resolved = bool(
        top
        and (
            top.product_number in explicit_numbers
            or (
                len(candidates) == 1
                and top.confidence_bps >= rules.thresholds.product_single_candidate_bps
            )
            or (
                top.confidence_bps >= rules.thresholds.product_auto_resolve_bps
                and margin >= rules.thresholds.product_min_margin_bps
            )
        )
    )
    if resolved:
        resolution = ProductResolution(
            status="resolved",
            product_number=top.product_number,
            reason_codes=["EXPLICIT_PRODUCT_NUMBER"]
            if top.product_number in explicit_numbers
            else ["PRODUCT_SCORE_AND_MARGIN_PASSED"],
            candidate_product_numbers=[item.product_number for item in candidates],
        )
    elif candidates:
        resolution = ProductResolution(
            status="needs_clarification",
            reason_codes=["PRODUCT_CANDIDATES_AMBIGUOUS"],
            candidate_product_numbers=[item.product_number for item in candidates],
        )
    else:
        resolution = ProductResolution(
            status="no_match",
            reason_codes=["PRODUCT_NOT_MENTIONED"],
        )
    return candidates, resolution


def _fault_candidates(content: str, rules: UnderstandingRules) -> list[FaultCandidate]:
    text = _normalized(content)
    candidates = []
    for fault in rules.fault_types:
        matched = []
        score = 0
        for alias in fault.aliases:
            if _contains(text, alias):
                score = max(score, 9300)
                matched.append(alias)
            else:
                ratio = _best_fuzzy_ratio(text, alias)
                if ratio >= rules.thresholds.product_fuzzy_ratio:
                    score = max(score, int(ratio * 8500))
                    matched.append(alias)
        if score:
            candidates.append(
                FaultCandidate(
                    fault_type=fault.fault_type,
                    label=fault.label,
                    confidence_bps=score,
                    matched_terms=list(dict.fromkeys(matched))[:12],
                )
            )
    candidates.sort(key=lambda item: (-item.confidence_bps, item.fault_type))
    return candidates


def _intent_candidates(
    content: str,
    faults: list[FaultCandidate],
    rules: UnderstandingRules,
) -> list[IntentCandidate]:
    text = _normalized(content)
    candidates = []
    for rule in sorted(rules.intent_rules, key=lambda item: -item.priority):
        matched = [phrase for phrase in rule.phrases if _contains(text, phrase)]
        if not matched and not (rule.match_fault and faults):
            continue
        candidates.append(
            IntentCandidate(
                intent=rule.intent,
                action=rule.action,
                route_key=rule.route_key,
                confidence_bps=9000 if matched else 8500,
                score_kind="rank_score",
                priority=rule.priority,
                key_fields={
                    "fault_types": ",".join(item.fault_type for item in faults)
                }
                if rule.match_fault and faults
                else {},
            )
        )
    return candidates or [
        IntentCandidate(
            intent="unknown",
            route_key="unclassified",
            confidence_bps=0,
            score_kind="rank_score",
            priority=0,
        )
    ]


def analyze_text(content: str) -> UnderstandingSignals:
    rules = get_understanding_rules()
    products, resolution = _product_candidates(content, rules)
    faults = _fault_candidates(content, rules)
    return UnderstandingSignals(
        rules_version=rules.version,
        intents=_intent_candidates(content, faults, rules),
        product_candidates=products,
        product_resolution=resolution,
        fault_candidates=faults,
    )


def _matching_intent_rule(
    candidate: IntentCandidate, rules: UnderstandingRules
) -> IntentRule | None:
    return next(
        (
            rule
            for rule in sorted(rules.intent_rules, key=lambda item: -item.priority)
            if rule.intent == candidate.intent and rule.action == candidate.action
        ),
        None,
    )


def enrich_understanding(parsed: Understanding, content: str) -> Understanding:
    signals = analyze_text(content)
    rules = get_understanding_rules()
    deterministic = {
        (item.intent, item.action): item for item in signals.intents if item.intent != "unknown"
    }
    merged = list(deterministic.values())
    for model_candidate in parsed.intents:
        key = (model_candidate.intent, model_candidate.action)
        if key in deterministic or (model_candidate.intent == "unknown" and deterministic):
            continue
        rule = _matching_intent_rule(model_candidate, rules)
        merged.append(
            model_candidate.model_copy(
                update={
                    "route_key": model_candidate.route_key
                    or (rule.route_key if rule else "unclassified"),
                    "priority": model_candidate.priority
                    if model_candidate.priority != 50
                    else (rule.priority if rule else 0),
                }
            )
        )
    merged.sort(key=lambda item: (-item.priority, item.intent, item.action))
    resolution = signals.product_resolution
    return parsed.model_copy(
        update={
            "rules_version": signals.rules_version,
            "intents": merged[:8] or signals.intents,
            "product_candidate": resolution.product_number
            if resolution.status == "resolved"
            else None,
            "product_candidates": signals.product_candidates,
            "product_resolution": resolution,
            "fault_candidates": signals.fault_candidates,
        }
    )


def _region_for(country: str | None, rules: UnderstandingRules) -> str | None:
    normalized_country = (country or "").strip().upper()
    if not normalized_country:
        return None
    return next(
        (
            region.region_id
            for region in rules.regions
            if normalized_country in {item.upper() for item in region.countries}
        ),
        None,
    )


def resolve_routes(
    intents: list[IntentCandidate],
    *,
    country: str | None,
    order_lookup_status: Literal[
        "found", "not_found", "error", "verification_required", "not_checked"
    ],
    dealer_authorization: Literal[
        "authorized", "unauthorized", "ambiguous", "unknown", "not_checked"
    ],
    available_fields: set[str] | None = None,
) -> list[RouteDecision]:
    rules = get_understanding_rules()
    available_fields = available_fields or set()
    region_id = _region_for(country, rules)
    context = {
        "order_lookup_status": order_lookup_status,
        "dealer_authorization": dealer_authorization,
    }
    decisions = []
    direct_intents = {"troubleshoot", "usage", "human_request", "complaint", "unknown"}
    for candidate in intents:
        request_item_id = candidate.request_item_id or ""
        route_key = candidate.route_key or "unclassified"
        if candidate.intent in direct_intents:
            decisions.append(
                RouteDecision(
                    rules_version=rules.version,
                    request_item_id=request_item_id,
                    intent=candidate.intent,
                    route_key=route_key,
                    route_id=f"intent_{route_key}",
                    status="manual_review"
                    if candidate.intent == "unknown"
                    else "routed",
                    service_path=route_key,
                    region_id=region_id,
                    order_lookup_status=order_lookup_status,
                    dealer_authorization=dealer_authorization,
                    reason_codes=["INTENT_ROUTE_SELECTED"],
                )
            )
            continue
        selected = next(
            (
                policy
                for policy in sorted(rules.routing_policies, key=lambda item: -item.priority)
                if all(
                    not accepted or context[field] in accepted
                    for field, accepted in policy.when.model_dump().items()
                )
            ),
            None,
        )
        route = selected or rules.default_route
        required_fields = [
            field for field in route.required_fields if field not in available_fields
        ]
        reason_codes = list(route.reason_codes)
        status = route.status
        if candidate.intent in {"policy", "after_sales"}:
            if not country:
                required_fields.append("country")
                reason_codes.append("REGION_REQUIRED")
                status = "needs_input"
            elif not region_id:
                reason_codes.append("REGION_POLICY_UNMAPPED")
                status = "manual_review"
        decisions.append(
            RouteDecision(
                rules_version=rules.version,
                request_item_id=request_item_id,
                intent=candidate.intent,
                route_key=route_key,
                route_id=route.route_id,
                status=status,
                service_path=route.service_path,
                region_id=region_id,
                order_lookup_status=order_lookup_status,
                dealer_authorization=dealer_authorization,
                reason_codes=list(dict.fromkeys(reason_codes)),
                required_fields=list(dict.fromkeys(required_fields)),
            )
        )
    return decisions
