import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.agent.clarification import can_ask_clarification
from app.agent.domain import facts, grant_for, put_fact, sha, value
from app.agent.planning import merge_round
from app.agent.provider import ProviderError
from app.agent.runtime import BudgetExceeded, StaleRun
from app.agent.schemas import (
    AgentDelegation,
    AgentResult,
    ClarificationRequest,
    KnowledgeInput,
    OrderInput,
    RuleInput,
)
from app.agent.turn.experts import TOOL_ALLOWLIST
from app.agent.tool_registry import tools_for_role
from app.agent.turn.questions import CLARIFY_INSTRUCTION, select_clarification
from app.agent.turn_context import active_tasks
from app.db import Delegation, Job, Service, SessionLocal, Task, now, uid


def execution_nodes(runtime, configured, *, expert_graph, structured):
    async def dispatch(state):
        runtime.checkpoint("dispatch", "preparing_next_step", {}, graph_state=state)
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            evidence = facts(db, service)
            pn = value(evidence, "product")
            product_context = service.agent_state.get("product_context") or {}
            product_id = (
                product_context.get("product_id")
                if pn and product_context.get("pn") == pn
                else None
            )
            order_ref = value(evidence, "order_ref")
            grant = grant_for(db, service, order_ref) if order_ref else None
            board = state["blackboard"]
            if board["input_version"] != service.evidence_version:
                raise StaleRun()
            inputs = []
            steps = board["steps"]
            by_id = {task.id: task for task in active_tasks(db, service)}
            for role, step in steps.items():
                task = by_id.get(step["task_id"])
                if (
                    not task
                    or task.version != step["version"]
                    or task.invalidated_at
                    or task.state.get("requires_reconciliation")
                    or task.status != ("blocked" if step.get("preflight") else "in_progress")
                    or (role == "order" and not grant)
                ):
                    raise StaleRun()
            knowledge_task = by_id.get(steps.get("knowledge", {}).get("task_id"))
            order_task = by_id.get(steps.get("order", {}).get("task_id"))
            skill_map = board.get("skills", {})
            if pn and knowledge_task:
                inputs.append(
                    (
                        knowledge_task,
                        KnowledgeInput(
                            product=pn,
                            product_id=product_id,
                            query=knowledge_task.detail[:2000],
                            locale=state["understanding"].get("locale", "zh-CN"),
                            tried_step_ids=knowledge_task.state.get("tried_step_ids", []),
                            skill_instructions=[
                                item["instructions"] for item in skill_map.get(knowledge_task.id, [])
                            ],
                            skill_refs=[
                                f"{item['name']}@{item['version']}"
                                for item in skill_map.get(knowledge_task.id, [])
                            ],
                        ),
                    )
                )
            if grant and order_task:
                inputs.append(
                    (
                        order_task,
                        OrderInput(
                            grant_id=grant.id,
                            order_ref=order_ref,
                            line_id=value(evidence, "line_id"),
                            skill_instructions=[
                                item["instructions"] for item in skill_map.get(order_task.id, [])
                            ],
                            skill_refs=[
                                f"{item['name']}@{item['version']}"
                                for item in skill_map.get(order_task.id, [])
                            ],
                        ),
                    )
                )
            delegated = []
            for task, task_input in inputs:
                delegation_id = uid()
                payload = AgentDelegation(
                    delegation_id=delegation_id,
                    session_id=service.id,
                    parent_run_id=job.id,
                    service_task_id=task.id,
                    input_hash=sha(task_input.model_dump()),
                    input_evidence_version=service.evidence_version,
                    expected_task_version=task.version,
                    controller_version=service.controller_epoch,
                    parent_lease_epoch=runtime.lease.isoformat(),
                    task_input=task_input,
                    allowed_tool_ids=list(tools_for_role(task_input.agent_role)),
                    budget_ref=runtime.attempt_id,
                    deadline_at=(now() + timedelta(seconds=90)).isoformat(),
                )
                db.add(
                    Delegation(
                        id=delegation_id,
                        session_id=service.id,
                        task_id=task.id,
                        attempt_id=runtime.attempt_id,
                        role=task_input.agent_role,
                        input_hash=payload.input_hash,
                        evidence_version=service.evidence_version,
                        controller_epoch=service.controller_epoch,
                        contract=payload.model_dump(),
                    )
                )
                delegated.append(payload)
        # No more than two experts run concurrently; both share persisted atomic budgets.
        completed = await asyncio.gather(
            *(
                expert_graph(runtime, item, configured).ainvoke(
                    {"delegation": item.model_dump()}, {"recursion_limit": 8}
                )
                for item in delegated
            ),
            return_exceptions=True,
        )
        for item, result in zip(delegated, completed, strict=True):
            if isinstance(result, StaleRun):
                raise result
            if isinstance(result, BudgetExceeded):
                raise result
            if isinstance(result, Exception):
                # One failed specialist must not discard the other's verified result.
                runtime.fail_node(
                    f"{item.task_input.agent_role}.",
                    getattr(result, "code", "EXPERT_FAILED"),
                )
                with SessionLocal.begin() as db:
                    service = db.scalar(
                        select(Service).where(Service.id == item.session_id).with_for_update()
                    )
                    if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                        raise StaleRun()
                    record = db.get(Delegation, item.delegation_id)
                    record.status = "failed"
                    record.result = {"error_code": "EXPERT_FAILED"}
        result = {
            "delegation_refs": [d.delegation_id for d in delegated],
            "blackboard": board,
        }
        runtime.complete(
            "dispatch",
            {
                "delegation_refs": result["delegation_refs"],
                "planned_roles": list(steps),
                "deferred_count": len(board["deferred"]),
                "completed_count": sum(not isinstance(item, Exception) for item in completed),
            },
            graph_state={**state, **result},
        )
        return result

    async def reduce(state):
        runtime.checkpoint(
            "reduce",
            "checking_policy",
            {"delegation_refs": state.get("delegation_refs", [])},
            graph_state=state,
        )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            job = db.get(Job, state["run_id"])
            if not runtime.valid(db, job, service):
                raise StaleRun()
            board = state["blackboard"]
            if board["input_version"] != service.evidence_version:
                raise StaleRun()
            refs = []
            # Validate all results against the same input version before applying any mutation.
            valid_results = []
            failed_results = []
            for delegation_id in state.get("delegation_refs", []):
                record = db.get(Delegation, delegation_id)
                task = db.get(Task, record.task_id)
                if record.status == "failed":
                    failed_results.append((record, task))
                    continue
                if not record.result or record.status != "completed":
                    continue
                result = AgentResult.model_validate(record.result)
                binding = AgentDelegation.model_validate(record.contract)
                if (
                    result.attempt_id != runtime.attempt_id
                    or result.delegation_id != record.id
                    or result.parent_run_id != state["run_id"]
                    or result.input_hash != record.input_hash
                    or result.input_evidence_version != service.evidence_version
                    or binding.expected_task_version != task.version
                    or binding.controller_version != service.controller_epoch
                    or binding.parent_lease_epoch != runtime.lease.isoformat()
                    or result.result.agent_role != record.role
                ):
                    record.status = "superseded"
                    continue
                valid_results.append((result, task))
            for record, task in failed_results:
                if record.role == "order":
                    put_fact(
                        db,
                        service,
                        "order_result",
                        {
                            "status": "error",
                            "lines": [],
                        },
                        record.id,
                        kind="authorized_tool",
                    )
                elif record.role == "knowledge":
                    task.state = {
                        **task.state,
                        "knowledge": {"status": "error", "sources": []},
                    }
            for result, task in valid_results:
                refs.append(result.result_id)
                if result.result.agent_role == "order":
                    output = result.result.model_dump(exclude={"agent_role"})
                    put_fact(
                        db,
                        service,
                        "order_result",
                        output,
                        result.result_id,
                        kind="authorized_tool",
                    )
                    lines = output["lines"]
                    if len(lines) == 1 and not value(facts(db, service), "line_id"):
                        put_fact(
                            db,
                            service,
                            "line_id",
                            lines[0]["line_id"],
                            result.result_id,
                            kind="authorized_tool",
                        )
                elif result.result.agent_role == "knowledge":
                    previous_hypotheses = {
                        item["hypothesis_id"]: item
                        for item in task.state.get("diagnostic_hypotheses", [])
                    }
                    merged_hypotheses = []
                    for hypothesis in result.result.hypotheses:
                        item = hypothesis.model_dump()
                        previous = previous_hypotheses.get(item["hypothesis_id"])
                        if previous:
                            item["status"] = previous.get("status", item["status"])
                            for field in (
                                "supporting_evidence_refs",
                                "contradicting_evidence_refs",
                                "unverified_conditions",
                            ):
                                item[field] = list(
                                    dict.fromkeys([*item.get(field, []), *previous.get(field, [])])
                                )[-20:]
                            item["next_test_ids"] = previous.get(
                                "next_test_ids", item["next_test_ids"]
                            )
                        merged_hypotheses.append(item)
                    task.state = {
                        **task.state,
                        "knowledge": result.result.model_dump(),
                        "diagnostic_hypotheses": merged_hypotheses,
                    }
                task.version += 1
            rule_step = board["steps"].get("rule")
            rule_updated = any(
                rule_step
                and task.id == rule_step["task_id"]
                and result.result.agent_role == "order"
                for result, task in valid_results
            )
            runtime.input_version = service.evidence_version
        # Rule expert runs after dependency reduction, never before order/diagnosis truth.
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == state["session_id"]).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                raise StaleRun()
            rule_task = db.get(Task, rule_step["task_id"]) if rule_step else None
            if rule_step:
                # A successful order result increments its task version once in reduce.
                if (
                    not rule_task
                    or rule_task.session_id != service.id
                    or rule_task.version != rule_step["version"] + int(rule_updated)
                    or rule_task.status
                    != ("blocked" if rule_step.get("preflight") else "in_progress")
                    or rule_task.invalidated_at
                ):
                    raise StaleRun()
                task_input = RuleInput(
                    action=rule_task.state.get("action", "none"), task_id=rule_task.id
                )
                binding = AgentDelegation(
                    delegation_id=uid(),
                    session_id=service.id,
                    parent_run_id=state["run_id"],
                    service_task_id=rule_task.id,
                    input_hash=sha(task_input.model_dump()),
                    input_evidence_version=service.evidence_version,
                    expected_task_version=rule_task.version,
                    controller_version=service.controller_epoch,
                    parent_lease_epoch=runtime.lease.isoformat(),
                    task_input=task_input,
                    allowed_tool_ids=list(tools_for_role("rule")),
                    budget_ref=runtime.attempt_id,
                    deadline_at=(now() + timedelta(seconds=60)).isoformat(),
                    dependency_result_refs=refs,
                )
                db.add(
                    Delegation(
                        id=binding.delegation_id,
                        attempt_id=runtime.attempt_id,
                        session_id=service.id,
                        task_id=rule_task.id,
                        role="rule",
                        input_hash=binding.input_hash,
                        evidence_version=service.evidence_version,
                        controller_epoch=service.controller_epoch,
                        contract=binding.model_dump(),
                    )
                )
            else:
                binding = None
        if binding:
            await expert_graph(runtime, binding, configured).ainvoke(
                {"delegation": binding.model_dump()}, {"recursion_limit": 8}
            )
            with SessionLocal.begin() as db:
                service = db.scalar(
                    select(Service).where(Service.id == state["session_id"]).with_for_update()
                )
                if not runtime.valid(db, db.get(Job, state["run_id"]), service):
                    raise StaleRun()
                record = db.get(Delegation, binding.delegation_id)
                if record.result and record.status == "completed":
                    result = AgentResult.model_validate(record.result)
                    task = db.get(Task, binding.service_task_id)
                    if (
                        result.delegation_id != binding.delegation_id
                        or result.attempt_id != runtime.attempt_id
                        or result.input_hash != binding.input_hash
                        or result.input_evidence_version != service.evidence_version
                        or binding.expected_task_version != task.version
                        or result.result.agent_role != "rule"
                    ):
                        record.status = "superseded"
                        raise StaleRun()
                    task.state = {**task.state, "rule": result.result.model_dump()}
                    task.state = {
                        **task.state,
                        "rule_context": {
                            "run_id": state["run_id"],
                            "evidence_version": service.evidence_version,
                            "action": task.state.get("action", "none"),
                        },
                    }
                    task.version += 1
                    refs.append(result.result_id)
        # Model-driven clarification on a retrieval miss (clarify.v1): when the
        # troubleshoot knowledge expert returned no usable answer and the SOP
        # steps are not exhausted, ask for the most important missing free-text
        # field before falling back to staff handoff.
        pending_clarification = None
        if configured:
            with SessionLocal() as db:
                reduce_service = db.get(Service, state["session_id"])
                selected_id = board["steps"].get("knowledge", {}).get("task_id")
                diagnostic = next(
                    (
                        t
                        for t in active_tasks(db, reduce_service)
                        if t.id == selected_id and t.kind == "troubleshoot"
                    ),
                    None,
                )
                knowledge = (diagnostic.state.get("knowledge") or {}) if diagnostic else {}
                no_answer = (
                    bool(knowledge)
                    and knowledge.get("retrieval_status") == "no_answer"
                    and not knowledge.get("sop_id")
                    and not (diagnostic.state.get("sop_exhausted") if diagnostic else False)
                )
                confirmed_facts = {
                    key: item.value.get("value")
                    for key, item in facts(db, reduce_service).items()
                    if item.status == "confirmed"
                }
                understanding = reduce_service.agent_state.get("understanding", {})
            if no_answer and can_ask_clarification(
                reduce_service,
                understanding.get("missing_info", []),
            ):
                try:
                    clarification = await structured(
                        ClarificationRequest,
                        CLARIFY_INSTRUCTION,
                        {
                            "message": (understanding.get("symptom") or "")[:1200],
                            "missing_info": understanding.get("missing_info", []),
                            "confirmed_facts": confirmed_facts,
                            "locale": understanding.get("locale", "zh-CN"),
                            "intents": [],
                        },
                        runtime,
                    )
                except ProviderError:
                    clarification = None
                pending_clarification = select_clarification(
                    state["session_id"], understanding, clarification, "retrieval"
                )
        reduced_board = merge_round(state, board, refs, runtime.input_version)
        refs = reduced_board["result_refs"]
        if pending_clarification:
            result = {
                "blackboard": reduced_board,
                "result_refs": refs,
                "go_clarify": True,
                "pending_clarification": pending_clarification,
            }
            runtime.complete(
                "reduce",
                {"result_refs": refs, "go_clarify": True},
                recovery={
                    "resume_from": "dispatch",
                    "safe_after": "clarify",
                },
                graph_state={**state, **result},
            )
            return result
        result = {"result_refs": refs, "blackboard": reduced_board}
        runtime.complete("reduce", {"result_refs": refs}, graph_state={**state, **result})
        return result

    return dispatch, reduce
