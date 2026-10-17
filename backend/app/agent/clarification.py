"""Persistent service-level clarification budget shared by every question path."""

from typing import Any

BUDGET_KEY = "clarification_budget"
BUDGET_VERSION = "clarification-budget.v1"


def clarification_limit(service: Any) -> int:
    strategy = (service.agent_state.get("emotion") or {}).get("strategy") or {}
    return max(0, int(strategy.get("max_clarification_questions", 2)))


def clarification_budget(service: Any) -> dict:
    stored = service.agent_state.get(BUDGET_KEY) or {}
    legacy_counts = service.agent_state.get("question_counts") or {}
    used = max(int(stored.get("used", 0)), sum(int(value) for value in legacy_counts.values()))
    by_field = {
        str(field): int(value)
        for field, value in (stored.get("by_field") or legacy_counts).items()
    }
    return {
        "version": BUDGET_VERSION,
        "used": used,
        "limit": clarification_limit(service),
        "by_field": by_field,
        "attempts": list(stored.get("attempts") or []),
    }


def can_ask_clarification(service: Any, fields: list[str] | None = None) -> bool:
    budget = clarification_budget(service)
    if budget["limit"] == 0:
        return False
    if not fields:
        return True
    return any(budget["by_field"].get(field, 0) < budget["limit"] for field in fields)


def consume_clarification(service: Any, field: str, source: str) -> bool:
    budget = clarification_budget(service)
    if budget["by_field"].get(field, 0) >= budget["limit"]:
        return False
    used = budget["used"] + 1
    by_field = dict(budget["by_field"])
    by_field[field] = by_field.get(field, 0) + 1
    attempts = [
        *budget["attempts"],
        {
            "sequence": used,
            "field": field,
            "source": source,
        },
    ]
    counts = dict(service.agent_state.get("question_counts") or {})
    counts[field] = counts.get(field, 0) + 1
    service.agent_state = {
        **service.agent_state,
        "question_counts": counts,
        BUDGET_KEY: {
            **budget,
            "used": used,
            "by_field": by_field,
            "attempts": attempts,
        },
    }
    return True
