import pytest
from sqlalchemy import func, select

from app.agent.domain import invalidate_product, put_fact
from app.agent.schemas import IntentCandidate
from app.agent.task_graph import (
    TaskPlanError,
    invalidate_task_subgraph,
    persist_task_plan,
    refresh_task_schedule,
)
from app.db import Message, Service, SessionLocal, Task, TaskDependency


def candidate(
    request_item_id: str,
    *,
    intent: str = "usage",
    depends_on: list[str] | None = None,
    mutex_group: str | None = None,
    priority: int = 50,
    order_line_id: str | None = None,
) -> IntentCandidate:
    key_fields = {"order_line_id": order_line_id} if order_line_id else {}
    return IntentCandidate(
        intent=intent,
        request_item_id=request_item_id,
        route_key=intent,
        priority=priority,
        key_fields=key_fields,
        depends_on_request_item_ids=depends_on or [],
        mutex_group=mutex_group,
    )


def service_fixture(db) -> tuple[Service, Message]:
    service = Service(owner="task-graph-owner", title="task graph")
    db.add(service)
    db.flush()
    message = Message(session_id=service.id, role="buyer", content="task graph fixture")
    db.add(message)
    db.flush()
    return service, message


def persist(db, service, message, candidates):
    return persist_task_plan(
        db,
        service,
        candidates=candidates,
        routes_by_request={},
        objective="test objective",
        content="test content",
        dialogue_act="issue",
        normalized_hash="a" * 64,
        source_message_id=message.id,
        product_id="T2080",
        order_ref="order-1",
    )


def test_persistent_edges_keep_same_intent_and_order_lines_independent():
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        candidates = [
            candidate("line-1-logistics", intent="logistics", order_line_id="line-1"),
            candidate("line-2-logistics", intent="logistics", order_line_id="line-2"),
            candidate(
                "line-1-refund",
                intent="after_sales",
                depends_on=["line-1-logistics"],
                order_line_id="line-1",
            ),
        ]
        first = persist(db, service, message, candidates)
        first_ids = {task.request_item_id: task.id for task in first}

        assert len(first_ids) == 3
        assert {task.order_line_id for task in first if task.kind == "logistics"} == {
            "line-1",
            "line-2",
        }
        assert next(task for task in first if task.request_item_id == "line-1-refund").status == (
            "blocked"
        )
        assert db.scalar(select(func.count()).select_from(TaskDependency)) == 1
        assert all(
            "depends_on_request_item_ids" not in task.state
            for task in first
        )

        edge_id = db.scalar(select(TaskDependency.id))
        first[0].state = {**first[0].state, "step_index": 2, "not_tried_count": 1}
        next(task for task in first if task.request_item_id == "line-1-refund").status = (
            "completed"
        )
        replay = persist(db, service, message, candidates)
        assert {task.request_item_id: task.id for task in replay} == first_ids
        assert replay[0].state["step_index"] == 2
        assert replay[0].state["not_tried_count"] == 1
        assert db.scalar(select(func.count()).select_from(Task)) == 3
        assert db.scalar(select(func.count()).select_from(TaskDependency)) == 1
        assert db.scalar(select(TaskDependency.id)) == edge_id


@pytest.mark.parametrize(
    ("candidates", "code"),
    [
        ([candidate("a", depends_on=["missing"])], "UNKNOWN_TASK_DEPENDENCY"),
        ([candidate("a", depends_on=["a"])], "SELF_TASK_DEPENDENCY"),
        (
            [
                candidate("a", depends_on=["b"]),
                candidate("b", depends_on=["a"]),
            ],
            "CYCLIC_TASK_DEPENDENCY",
        ),
    ],
)
def test_invalid_dependency_plans_fail_closed(candidates, code):
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        with pytest.raises(TaskPlanError) as raised:
            persist(db, service, message, candidates)
        assert raised.value.code == code
        assert db.scalar(select(func.count()).select_from(Task)) == 0


def test_dependency_completion_and_mutex_release_are_deterministic():
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        tasks = persist(
            db,
            service,
            message,
            [
                candidate("first", mutex_group="order:1", priority=90),
                candidate("second", mutex_group="order:1", priority=10),
                candidate("downstream", depends_on=["first"]),
            ],
        )
        by_request = {task.request_item_id: task for task in tasks}

        assert by_request["first"].status == "in_progress"
        assert by_request["second"].status == "blocked"
        assert by_request["second"].state["blocked_reason"] == "MUTEX_GROUP_BUSY"
        assert by_request["downstream"].status == "blocked"

        by_request["first"].status = "completed"
        refresh_task_schedule(db, service.id)

        assert by_request["second"].status == "in_progress"
        assert by_request["downstream"].status == "in_progress"


def test_dependency_outcome_mismatch_invalidates_entire_downstream_chain():
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        tasks = persist(
            db,
            service,
            message,
            [
                candidate("root"),
                candidate("child", depends_on=["root"]),
                candidate("grandchild", depends_on=["child"]),
            ],
        )
        by_request = {task.request_item_id: task for task in tasks}
        by_request["root"].status = "rejected"

        refresh_task_schedule(db, service.id)

        for request_item_id in ("child", "grandchild"):
            task = by_request[request_item_id]
            assert task.status == "cancelled"
            assert task.invalidated_reason == "DEPENDENCY_OUTCOME_MISMATCH"
            assert task.outcome_code == "DEPENDENCY_OUTCOME_MISMATCH"


def test_invalidation_propagates_and_external_terminal_result_requires_reconciliation():
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        tasks = persist(
            db,
            service,
            message,
            [
                candidate("root"),
                candidate("child", depends_on=["root"]),
                candidate("external", intent="after_sales", depends_on=["child"]),
            ],
        )
        by_request = {task.request_item_id: task for task in tasks}
        by_request["root"].status = "completed"
        refresh_task_schedule(db, service.id)
        by_request["child"].status = "completed"
        refresh_task_schedule(db, service.id)
        by_request["external"].status = "completed"

        invalidated = invalidate_task_subgraph(
            db,
            service.id,
            [by_request["root"].id],
            reason="UPSTREAM_RESULT_CHANGED",
            evidence_version=2,
        )

        assert invalidated == {task.id for task in tasks}
        assert by_request["root"].status == "blocked"
        assert by_request["child"].status == "blocked"
        assert by_request["external"].status == "completed"
        assert by_request["external"].state["requires_reconciliation"] is True


def test_product_correction_invalidates_completed_downstream_results():
    with SessionLocal.begin() as db:
        service, message = service_fixture(db)
        put_fact(db, service, "product", "T2080", "fixture:product")
        tasks = persist(
            db,
            service,
            message,
            [
                candidate("diagnosis", intent="troubleshoot"),
                candidate("guidance", depends_on=["diagnosis"]),
            ],
        )
        by_request = {task.request_item_id: task for task in tasks}
        by_request["diagnosis"].status = "completed"
        refresh_task_schedule(db, service.id)
        by_request["guidance"].status = "completed"

        invalidate_product(db, service, "T8D04", "fixture:correction")

        assert all(task.status == "blocked" for task in tasks)
        assert all(task.invalidated_reason == "PRODUCT_CONTEXT_CHANGED" for task in tasks)
        assert all(task.evidence_version == service.evidence_version for task in tasks)
