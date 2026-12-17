"""Bounded expert graphs for order, knowledge and policy tasks."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from app.agent.domain import find_sops, sha
from app.agent.provider import ProviderError
from app.agent.runtime import StaleRun
from app.agent.schemas import AgentResult, ExpertPlan, KnowledgeSelection
from app.agent.tools import build_diagnostic_hypotheses, execute_agent_tool
from app.db import Delegation, Job, Service, SessionLocal, Task, uid
from app.knowledge_release import active_projection, sop_hash

from app.agent.tool_registry import tools_for_role


TOOL_ALLOWLIST = {role: list(tools_for_role(role)) for role in ("order", "knowledge", "rule")}


class ExpertState(TypedDict, total=False):
    delegation: dict
    plan: str
    result: dict
    tool_run_refs: list[str]


def expert_graph(runtime, binding, configured, *, structured):
    async def load(state):
        runtime.checkpoint(
            f"{binding.task_input.agent_role}.load",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[binding.task_input.agent_role],
            {
                "delegation_id": binding.delegation_id,
                "skill_refs": getattr(binding.task_input, "skill_refs", []),
            },
        )
        runtime.complete(
            f"{binding.task_input.agent_role}.load",
            {"delegation_id": binding.delegation_id},
        )
        return {}

    async def plan(state):
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.plan",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {
                "delegation_id": binding.delegation_id,
                "skill_refs": getattr(binding.task_input, "skill_refs", []),
            },
        )
        default = TOOL_ALLOWLIST[role][0]
        if configured and role != "rule":
            # 工具选择是轻量分类任务：用 classify 角色（可配快速非思考模型），
            # 避免思考模型长推理拖慢专家链路（曾出现 45s+）。
            choice = await structured(
                ExpertPlan,
                "Select one tool from allowed_tool_ids for this registered task. "
                "Never change arguments or delegate. "
                "Tools return truth; do not decide eligibility.",
                {
                    "task": binding.task_input.model_dump(),
                    "allowed_tool_ids": binding.allowed_tool_ids,
                },
                runtime,
                role="classify",
            )
            if choice.tool_id not in binding.allowed_tool_ids:
                raise ProviderError("TOOL_NOT_ALLOWED")
            default = choice.tool_id
        runtime.complete(
            f"{role}.plan",
            {"delegation_id": binding.delegation_id, "tool_id": default},
        )
        return {"plan": default}

    async def tool(state):
        runtime.consume("tool")
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.tool",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {"delegation_id": binding.delegation_id, "tool_id": state["plan"]},
        )
        output, tool_run_id = await execute_agent_tool(runtime, binding, state["plan"])
        sops = []
        knowledge_task_kind = ""
        if role == "knowledge":
            with SessionLocal() as db:
                projection = active_projection(db)
                sops = find_sops(
                    db,
                    binding.task_input.product,
                    binding.task_input.query,
                    db.get(Service, binding.session_id),
                )
                sops = [sop for sop in sops if projection.allows("sop", sop.id, sop_hash(sop))]
                task = db.get(Task, binding.service_task_id)
                knowledge_task_kind = task.kind if task else ""
        if (
            role == "knowledge"
            and configured
            and output.retrieval_status == "answerable"
            and output.sources
        ):
            try:
                selection = await structured(
                    KnowledgeSelection,
                    "Select only sources which support this symptom; empty selection "
                    "means no answer. "
                    "Choose a SOP only from provided published SOP IDs, never invent a step.",
                    {
                        "query": binding.task_input.query,
                        "product": binding.task_input.product,
                        "sources": output.sources,
                        "published_sop_ids": [s.id for s in sops],
                    },
                    runtime,
                    role="classify",
                )
            except ProviderError:
                selection = None
            if selection is not None:
                if any(s not in output.source_ids for s in selection.source_ids):
                    raise ProviderError("UNSUPPORTED_CITATION")
                if selection.sop_id and selection.sop_id not in {s.id for s in sops}:
                    raise ProviderError("UNPUBLISHED_SOP")
                output.sources = [s for s in output.sources if s["id"] in selection.source_ids]
                output.source_ids = selection.source_ids
                output.sop_id = selection.sop_id
                output.status = "supported" if output.sources or output.sop_id else "no_answer"
                # found must stay in sync with the final status: a selection that
                # discards every retrieved source is a no_answer outcome, not a
                # found one, otherwise the KnowledgeResult validator rejects it.
                output.found = bool(output.sources or output.sop_id)
                output.retrieval_status = "answerable" if output.found else "no_answer"
        if role == "knowledge":
            selected_sops = [sop for sop in sops if not output.sop_id or sop.id == output.sop_id]
            output.hypotheses = (
                build_diagnostic_hypotheses(
                    binding.task_input.product,
                    binding.task_input.query,
                    output.sources,
                    selected_sops,
                )
                if knowledge_task_kind == "troubleshoot"
                else []
            )
        runtime.complete(
            f"{role}.tool",
            {
                "delegation_id": binding.delegation_id,
                "tool_run_id": tool_run_id,
                "result_sha256": sha(output.model_dump()),
            },
        )
        return {"result": output.model_dump(), "tool_run_refs": [tool_run_id]}

    async def verify(state):
        role = binding.task_input.agent_role
        runtime.checkpoint(
            f"{role}.verify",
            {
                "order": "checking_order",
                "knowledge": "searching_guidance",
                "rule": "checking_policy",
            }[role],
            {"delegation_id": binding.delegation_id},
        )
        result = AgentResult(
            result_id=uid(),
            delegation_id=binding.delegation_id,
            attempt_id=runtime.attempt_id,
            parent_run_id=binding.parent_run_id,
            input_hash=binding.input_hash,
            input_evidence_version=binding.input_evidence_version,
            status="completed",
            result=state["result"],
            tool_run_refs=state.get("tool_run_refs", []),
            evidence_refs=binding.evidence_refs,
        )
        with SessionLocal.begin() as db:
            service = db.scalar(
                select(Service).where(Service.id == binding.session_id).with_for_update()
            )
            if not runtime.valid(db, db.get(Job, binding.parent_run_id), service):
                raise StaleRun()
            record = db.get(Delegation, binding.delegation_id)
            record.status = "completed"
            record.result = result.model_dump()
        runtime.complete(
            f"{role}.verify",
            {
                "delegation_id": binding.delegation_id,
                "result_id": result.result_id,
                "result_sha256": sha(result.model_dump()),
            },
        )
        return {}

    graph = StateGraph(ExpertState)
    for name, node in (
        ("load", load),
        ("plan", plan),
        ("tool", tool),
        ("verify", verify),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "load")
    graph.add_edge("load", "plan")
    graph.add_edge("plan", "tool")
    graph.add_edge("tool", "verify")
    graph.add_edge("verify", END)
    return graph.compile()
