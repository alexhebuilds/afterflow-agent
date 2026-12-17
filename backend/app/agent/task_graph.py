"""Persistent task DAG validation, registration, scheduling, and invalidation."""

from collections import defaultdict
from collections.abc import Iterable
from graphlib import TopologicalSorter
from typing import Any

from sqlalchemy import delete, select

from app.db import Evidence, Task, TaskDependency, now

TERMINAL_TASK_STATUSES = {"completed", "cancelled", "rejected"}
SCHEDULABLE_TASK_STATUSES = {"pending", "blocked", "in_progress"}

TASK_TITLES = {
    "troubleshoot": "故障排查",
    "usage": "使用咨询",
    "logistics": "物流查询",
    "after_sales": "售后办理",
    "policy": "政策核验",
}


class TaskPlanError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _request_id(candidate: Any) -> str:
    value = str(candidate.request_item_id or "").strip()
    if not value:
        raise TaskPlanError("MISSING_REQUEST_ITEM_ID", "任务缺少稳定 request_item_id")
    return value


def _validate_acyclic(graph: dict[str, set[str]]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise TaskPlanError("CYCLIC_TASK_DEPENDENCY", f"任务依赖存在环：{node}")
        visiting.add(node)
        for predecessor in graph.get(node, set()):
            visit(predecessor)
        visiting.remove(node)
        visited.add(node)

    for node in sorted(graph):
        visit(node)


def validate_task_plan(db, session_id: str, candidates: Iterable[Any]) -> dict[str, Task]:
    candidates = list(candidates)
    request_ids = [_request_id(candidate) for candidate in candidates]
    if len(request_ids) != len(set(request_ids)):
        raise TaskPlanError("DUPLICATE_REQUEST_ITEM_ID", "同一计划包含重复 request_item_id")

    tasks = list(
        db.scalars(
            select(Task).where(
                Task.session_id == session_id,
                Task.origin == "agent",
                Task.request_item_id.is_not(None),
            )
        )
    )
    by_request = {task.request_item_id: task for task in tasks if task.request_item_id}
    known_request_ids = set(by_request) | set(request_ids)

    graph: dict[str, set[str]] = {request_id: set() for request_id in known_request_ids}
    task_by_id = {task.id: task for task in tasks}
    planned = set(request_ids)
    for edge in db.scalars(
        select(TaskDependency).where(TaskDependency.session_id == session_id)
    ):
        task = task_by_id.get(edge.task_id)
        predecessor = task_by_id.get(edge.depends_on_task_id)
        if (
            task
            and predecessor
            and task.request_item_id
            and predecessor.request_item_id
            and task.request_item_id not in planned
        ):
            graph[task.request_item_id].add(predecessor.request_item_id)

    for candidate in candidates:
        request_id = _request_id(candidate)
        dependencies = set(candidate.depends_on_request_item_ids)
        if request_id in dependencies:
            raise TaskPlanError("SELF_TASK_DEPENDENCY", f"任务不能依赖自身：{request_id}")
        unknown = dependencies - known_request_ids
        if unknown:
            raise TaskPlanError(
                "UNKNOWN_TASK_DEPENDENCY",
                f"任务 {request_id} 引用了未知依赖：{sorted(unknown)}",
            )
        graph[request_id] = dependencies

    _validate_acyclic(graph)
    return by_request


def _task_state(candidate: Any, route: Any, normalized_hash: str) -> dict:
    return {
        "action": candidate.action,
        "request_item_id": candidate.request_item_id,
        "intent_evidence_refs": candidate.evidence_refs,
        "dependencies": candidate.dependencies,
        "missing_fields": candidate.missing_fields,
        "mutex_group": candidate.mutex_group,
        "score_kind": candidate.score_kind,
        "priority": candidate.priority,
        "route_key": candidate.route_key,
        "route_decision": route.model_dump() if route else None,
        "normalized_request_hash": normalized_hash,
    }


def persist_task_plan(
    db,
    service,
    *,
    candidates: Iterable[Any],
    routes_by_request: dict[str, Any],
    objective: str,
    content: str,
    dialogue_act: str,
    normalized_hash: str,
    source_message_id: str,
    product_id: str | None,
    order_ref: str | None,
) -> list[Task]:
    candidates = list(candidates)
    existing_by_request = validate_task_plan(db, service.id, candidates)
    plan_version = int(service.agent_state.get("task_plan_version", 0)) + 1
    planned_tasks: dict[str, Task] = {}
    edge_sync_request_ids: set[str] = set()

    for candidate in candidates:
        request_id = _request_id(candidate)
        route = routes_by_request.get(request_id)
        existing = existing_by_request.get(request_id)
        state = _task_state(candidate, route, normalized_hash)
        if existing:
            planned_tasks[request_id] = existing
            # Replaying a completed user request is idempotent. Dependency-driven
            # invalidations may be replanned, but external side effects never are.
            if existing.status in TERMINAL_TASK_STATUSES and not existing.invalidated_at:
                continue
            if existing.state.get("requires_reconciliation"):
                continue
            addition = content.strip()
            if (
                dialogue_act in {"issue", "follow_up"}
                and addition
                and addition not in existing.detail
            ):
                existing.detail = f"{existing.detail}\n补充：{addition}"[:4000]
            existing.kind = candidate.intent
            merged_state = {**existing.state, **state}
            merged_state.pop("depends_on_request_item_ids", None)
            existing.state = merged_state
            existing.status = "pending"
            existing.identity_status = "resolved"
            existing.product_id = product_id
            existing.order_ref = candidate.key_fields.get("order_ref") or order_ref
            existing.order_line_id = candidate.key_fields.get("order_line_id")
            existing.source_message_id = source_message_id
            existing.plan_version = plan_version
            existing.mutex_group = candidate.mutex_group
            existing.evidence_version = service.evidence_version
            existing.invalidated_at = None
            existing.invalidated_reason = None
            existing.outcome_code = None
            existing.version += 1
            edge_sync_request_ids.add(request_id)
            continue

        task = Task(
            session_id=service.id,
            origin="agent",
            kind=candidate.intent,
            title=TASK_TITLES[candidate.intent],
            detail=objective,
            status="pending",
            state=state,
            request_item_id=request_id,
            identity_status="resolved",
            product_id=product_id,
            order_ref=candidate.key_fields.get("order_ref") or order_ref,
            order_line_id=candidate.key_fields.get("order_line_id"),
            source_message_id=source_message_id,
            plan_version=plan_version,
            mutex_group=candidate.mutex_group,
            evidence_version=service.evidence_version,
        )
        db.add(task)
        planned_tasks[request_id] = task
        edge_sync_request_ids.add(request_id)

    db.flush()
    planned_ids = [
        planned_tasks[request_id].id
        for request_id in edge_sync_request_ids
    ]
    if planned_ids:
        db.execute(delete(TaskDependency).where(TaskDependency.task_id.in_(planned_ids)))
    for candidate in candidates:
        request_id = _request_id(candidate)
        if request_id not in edge_sync_request_ids:
            continue
        task = planned_tasks[request_id]
        for predecessor_request_id in candidate.depends_on_request_item_ids:
            predecessor = planned_tasks.get(predecessor_request_id) or existing_by_request.get(
                predecessor_request_id
            )
            if not predecessor or predecessor.session_id != service.id:
                raise TaskPlanError(
                    "UNKNOWN_TASK_DEPENDENCY",
                    f"无法解析任务依赖：{predecessor_request_id}",
                )
            db.add(
                TaskDependency(
                    session_id=service.id,
                    task_id=task.id,
                    depends_on_task_id=predecessor.id,
                    dependency_type="hard",
                    required_outcomes=["completed"],
                    created_plan_version=plan_version,
                )
            )
    db.flush()
    service.agent_state = {
        **service.agent_state,
        "task_plan_version": plan_version,
    }
    refresh_task_schedule(db, service.id)
    return list(planned_tasks.values())


def _set_status(task: Task, status: str, blocked_reason: str | None = None) -> None:
    state = dict(task.state)
    if blocked_reason:
        state["blocked_reason"] = blocked_reason
    else:
        state.pop("blocked_reason", None)
    if task.status != status or state != task.state:
        task.status = status
        task.state = state
        task.version += 1


def refresh_task_schedule(
    db, session_id: str, *, confirmed: set[str] | None = None
) -> list[Task]:
    tasks = list(
        db.scalars(
            select(Task)
            .where(Task.session_id == session_id, Task.origin == "agent")
            .order_by(Task.created_at, Task.id)
        )
    )
    task_by_id = {task.id: task for task in tasks}
    predecessors: dict[str, list[tuple[Task, TaskDependency]]] = defaultdict(list)
    for edge in db.scalars(
        select(TaskDependency)
        .where(TaskDependency.session_id == session_id)
        .order_by(TaskDependency.created_at, TaskDependency.id)
    ):
        predecessor = task_by_id.get(edge.depends_on_task_id)
        if predecessor:
            predecessors[edge.task_id].append((predecessor, edge))

    if confirmed is None:
        confirmed = {
            item.field
            for item in db.scalars(select(Evidence).where(
                Evidence.session_id == session_id, Evidence.status == "confirmed"
            ))
            if item.value.get("value")
        }
    # Multiple tasks may be created in one flush. UUID order need not be DAG order.
    dependencies = {
        task.id: [parent.id for parent, _ in predecessors.get(task.id, [])]
        for task in tasks
    }
    eligible: list[Task] = []
    for task_id in TopologicalSorter(dependencies).static_order():
        task = task_by_id[task_id]
        if task.status in TERMINAL_TASK_STATUSES or task.status not in SCHEDULABLE_TASK_STATUSES:
            continue
        if task.invalidated_at:
            _set_status(task, "blocked", task.invalidated_reason or "TASK_INVALIDATED")
            continue
        dependency_block = None
        for predecessor, edge in predecessors.get(task.id, []):
            accepted = (
                predecessor.status in edge.required_outcomes
                or predecessor.outcome_code in edge.required_outcomes
            )
            if accepted:
                continue
            if predecessor.status in TERMINAL_TASK_STATUSES:
                timestamp = now()
                task.invalidated_at = timestamp
                task.invalidated_reason = "DEPENDENCY_OUTCOME_MISMATCH"
                task.outcome_code = "DEPENDENCY_OUTCOME_MISMATCH"
                _set_status(task, "cancelled", "DEPENDENCY_OUTCOME_MISMATCH")
                dependency_block = "DEPENDENCY_OUTCOME_MISMATCH"
                break
            dependency_block = "DEPENDENCY_NOT_READY"
        if dependency_block:
            if task.status not in TERMINAL_TASK_STATUSES:
                _set_status(task, "blocked", dependency_block)
            continue
        # A later turn can supply missing evidence without restating the intent.
        if set(task.state.get("missing_fields") or ()) - confirmed:
            _set_status(task, "blocked", "MISSING_REQUIRED_INPUT")
            continue
        eligible.append(task)

    occupied_groups = {
        task.mutex_group
        for task in tasks
        if task.mutex_group
        and task.status not in SCHEDULABLE_TASK_STATUSES
        and task.status not in TERMINAL_TASK_STATUSES
    }
    selected_groups: set[str] = set()
    for task in sorted(
        eligible,
        key=lambda item: (
            -int(item.state.get("priority", 0)),
            item.created_at,
            item.id,
        ),
    ):
        if task.mutex_group and (
            task.mutex_group in occupied_groups or task.mutex_group in selected_groups
        ):
            _set_status(task, "blocked", "MUTEX_GROUP_BUSY")
            continue
        if task.mutex_group:
            selected_groups.add(task.mutex_group)
        _set_status(task, "in_progress")
    return tasks


def invalidate_task_subgraph(
    db,
    session_id: str,
    root_task_ids: Iterable[str],
    *,
    reason: str,
    evidence_version: int,
) -> set[str]:
    tasks = list(db.scalars(select(Task).where(Task.session_id == session_id)))
    task_by_id = {task.id: task for task in tasks}
    downstream: dict[str, set[str]] = defaultdict(set)
    for edge in db.scalars(
        select(TaskDependency).where(TaskDependency.session_id == session_id)
    ):
        downstream[edge.depends_on_task_id].add(edge.task_id)

    invalidated = set(root_task_ids)
    pending = list(invalidated)
    while pending:
        current = pending.pop()
        for child in downstream.get(current, set()):
            if child not in invalidated:
                invalidated.add(child)
                pending.append(child)

    timestamp = now()
    for task_id in invalidated:
        task = task_by_id.get(task_id)
        if not task:
            continue
        task.invalidated_at = timestamp
        task.invalidated_reason = reason
        task.evidence_version = evidence_version
        state = {
            **task.state,
            "invalidated": True,
            "invalidation_reason": reason,
        }
        if task.status == "waiting_external" or (
            task.status in TERMINAL_TASK_STATUSES and task.kind == "after_sales"
        ):
            state["requires_reconciliation"] = True
        else:
            task.status = "blocked"
            task.outcome_code = None
        task.state = state
        task.version += 1
    return invalidated
