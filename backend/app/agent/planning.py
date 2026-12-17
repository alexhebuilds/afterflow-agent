"""Plan ready tasks and permit one more independent knowledge lookup per turn."""

from app.agent.domain import TERMINAL, facts, grant_for, value
from app.agent.observability import emit_observation
from app.agent.orchestration import execution_board
from app.agent.runtime import StaleRun
from app.agent.skill_loader import match_skills
from app.agent.task_graph import refresh_task_schedule
from app.config import get_settings
from app.db import RunAttempt, SessionLocal, now


def planner(runtime, state):
    runtime.checkpoint("planner", "preparing_next_step", {}, graph_state=state)
    followup = state.get("evaluation", {}).get("task_id")
    with SessionLocal.begin() as db:
        service, job = runtime.lock(db)
        if not runtime.valid(db, job, service):
            raise StaleRun()
        evidence = facts(db, service)
        tasks = refresh_task_schedule(
            db, service.id, confirmed={k for k in evidence if value(evidence, k)}
        )
        tasks = [t for t in tasks if t.status not in TERMINAL]
        order_ref = value(evidence, "order_ref")
        if followup:
            tasks = [t for t in tasks if t.id == followup and t.kind in {"usage", "troubleshoot"}]
        board = execution_board(
            tasks,
            evidence,
            version=service.evidence_version,
            message_id=state["source_message_id"],
            order_ref=order_ref,
            authorized=bool(not followup and order_ref and grant_for(db, service, order_ref)),
        )
        if followup and "knowledge" not in board["steps"]:
            raise StaleRun()
        board["skills"] = {
            task.id: [
                {"name": skill.name, "version": skill.version, "instructions": skill.instructions}
                for skill in match_skills(get_settings().skills_dir, task.kind, task.detail)
            ]
            for task in tasks
        }
    result = {"blackboard": board, "round_no": state.get("round_no", 0) + 1}
    if followup:
        result["previous_board"] = state["blackboard"]
    runtime.complete(
        "planner",
        {"round": result["round_no"], "roles": list(board["steps"]), "risk": state["risk"]},
        graph_state={**state, **result},
    )
    return result


def evaluate_plan(state, counters, remaining_seconds, configured):
    if state.get("go_clarify"):
        return {"next": "clarify", "reason": "missing_input"}
    board = state["blackboard"]
    done = {"next": "respond", "reason": "complete"}
    if state["round_no"] >= 2:
        return {**done, "reason": "round_limit"}
    if state["risk"] not in {"informational", "guidance"} or "rule" in board["steps"]:
        return {**done, "reason": "restricted"}
    if not board.get("result_refs") or "knowledge" not in board["steps"]:
        return {**done, "reason": "no_progress"}
    # Reserve planner + dispatch + four expert checkpoints + reduce + response.
    if (
        counters.get("transition", 0) + 8 > 24
        or counters.get("tool", 0) >= 8
        or (configured and counters.get("model", 0) + 4 > 8)
        or remaining_seconds < 10
    ):
        return {**done, "reason": "budget"}
    for key, reason in board["deferred"].items():
        if reason == "ROLE_BUSY" and key != board["steps"]["knowledge"]["task_id"]:
            return {"next": "planner", "reason": "ready_knowledge", "task_id": key}
    return done


def evaluator(runtime, state, configured):
    with SessionLocal() as db:
        attempt = db.get(RunAttempt, runtime.attempt_id)
        decision = evaluate_plan(
            state, attempt.counters, (runtime.lease - now()).total_seconds(), configured
        )
    emit_observation(
        name="agent.evaluator",
        as_type="evaluator",
        input_data={"round_no": state.get("round_no", 0)},
        output=decision,
        metadata={
            "run_id": runtime.job_id,
            "attempt_id": runtime.attempt_id,
            "reason": decision.get("reason"),
            "replanned": decision["next"] == "planner",
        },
    )
    return {"evaluation": decision}


def merge_round(state, board, refs, version):
    """Keep first-round tasks and citations available when rendering the reply."""
    previous = state.get("previous_board") or {}
    deferred = dict(previous.get("deferred", {}))
    deferred.update(board["deferred"])
    for step in board["steps"].values():
        deferred.pop(step["task_id"], None)
    return {
        **board,
        "deferred": deferred,
        "result_refs": list(dict.fromkeys([*previous.get("result_refs", []), *refs])),
        "round_steps": [*previous.get("round_steps", []), board["steps"]],
        "output_version": version,
    }
