"""Per-turn routing and bounded planning over the persistent task DAG."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class IntentCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["usage", "troubleshoot", "other"]
    confidence_bps: int = Field(ge=0, le=10000)
    single_read_only_request: bool

    def accepts(self, expected: str) -> bool:
        return (
            self.single_read_only_request
            and self.intent == expected
            and self.intent != "other"
            and self.confidence_bps >= 9000
        )


def route_turn(local, *, enabled, ambiguous, has_media, has_context, compact, classifier):
    if not enabled or ambiguous or local.safety or local.human_requested:
        return "local"
    if not has_media and local.dialogue_act in {"greeting", "thanks", "acknowledgement"}:
        return "local"
    if compact:
        return "material"
    if classifier and not has_context and not has_media and len(local.intents) == 1:
        candidate = local.intents[0]
        if (
            local.dialogue_act == "issue"
            and candidate.intent in {"usage", "troubleshoot"}
            and candidate.action == "none"
            and candidate.confidence_bps >= 8500
            and local.product_resolution.status == "resolved"
        ):
            return "classify"
    return "full"


def execution_board(tasks, evidence, *, version, message_id, order_ref, authorized):
    """Select one slot per specialist. Rule evaluation follows evidence reduction."""
    board = {
        "input_version": version,
        "facts": {k: {"id": v.id, "status": v.status} for k, v in evidence.items()},
        "steps": {},
        "deferred": {},
    }
    steps = board["steps"]
    preflight = None
    for task in sorted(
        tasks,
        key=lambda t: (-int(t.state.get("priority", 0)), t.source_message_id != message_id, t.id),
    ):
        if task.invalidated_at or task.state.get("requires_reconciliation"):
            board["deferred"][task.id] = "INVALIDATED"
            continue
        if task.status != "in_progress":
            reason = task.state.get("blocked_reason") or "NOT_READY"
            board["deferred"][task.id] = reason
            # Explain missing proof without querying an order or unblocking the task.
            if (
                preflight is None
                and task.kind == "policy"
                and task.status == "blocked"
                and reason == "MISSING_REQUIRED_INPUT"
                and not order_ref
                and not task.order_ref
                and task.state.get("action", "none") == "none"
                and board["facts"].get("product", {}).get("status") == "confirmed"
            ):
                preflight = {"task_id": task.id, "version": task.version, "preflight": True}
            continue
        if task.kind in {"usage", "troubleshoot"}:
            role = "knowledge"
            if board["facts"].get("product", {}).get("status") != "confirmed":
                board["deferred"][task.id] = "PRODUCT_UNCONFIRMED"
                continue
        elif task.kind in {"policy", "logistics", "after_sales"}:
            role = "rule"
            if task.order_ref and task.order_ref != order_ref:
                board["deferred"][task.id] = "ORDER_MISMATCH"
                continue
        else:
            continue
        if role in steps:
            board["deferred"][task.id] = "ROLE_BUSY"
            continue
        step = {"task_id": task.id, "version": task.version}
        if role == "rule" and authorized and order_ref:
            steps["order"] = step.copy()
        steps[role] = step
    if preflight and "rule" not in steps:
        steps["rule"] = preflight
    return board
