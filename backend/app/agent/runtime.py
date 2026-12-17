"""Harness leases, shared counters, durable node history and attempt manifests."""

import json

from sqlalchemy import func, select

from app.agent.audit import append_decision_event
from app.agent.domain import POLICY, POLICY_SHA, sha
from app.agent.observability import emit_observation
from app.db import Event, Job, NodeExecution, RunAttempt, Service, SessionLocal, now


class StaleRun(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


def checkpoint_snapshot(node, state, graph_state, input_version):
    serialized_state = json.loads(json.dumps(state, ensure_ascii=False))
    serialized_graph = (
        json.loads(json.dumps(graph_state, ensure_ascii=False))
        if graph_state is not None
        else None
    )
    return {
        "schema_version": "graph-checkpoint.v1",
        "node": node,
        "input_version": input_version,
        "state": serialized_state,
        "graph_state": serialized_graph,
        "graph_state_sha256": sha(serialized_graph) if serialized_graph is not None else None,
        "at": now().isoformat(),
    }


def hydrate_graph_state(attempt, service, job):
    checkpoint = attempt.checkpoint or {}
    graph_state = checkpoint.get("graph_state")
    if (
        checkpoint.get("schema_version") != "graph-checkpoint.v1"
        or checkpoint.get("input_version") != service.evidence_version
        or not isinstance(graph_state, dict)
        or checkpoint.get("graph_state_sha256") != sha(graph_state)
        or graph_state.get("session_id") != service.id
        or graph_state.get("run_id") != job.id
        or graph_state.get("source_message_id") != job.message_id
    ):
        return None
    restored = json.loads(json.dumps(graph_state, ensure_ascii=False))
    # A new attempt must plan against current facts, never replay a stale second round.
    for field in (
        "attempt_id", "delegation_refs", "result_refs", "response", "blackboard",
        "previous_board", "round_no", "evaluation", "go_clarify", "risk",
    ):
        restored.pop(field, None)
    restored["resume_from"] = "dispatch"
    restored["stop"] = False
    return restored


class Runtime:
    def __init__(self, job_id, attempt_id, lease, epoch, cancel_version, input_version):
        self.job_id = job_id
        self.attempt_id = attempt_id
        self.lease = lease
        self.epoch = epoch
        self.cancel_version = cancel_version
        self.input_version = input_version

    def valid(self, db, job, service):
        return (
            job
            and service
            and job.state == "running"
            and job.current_attempt_id == self.attempt_id
            and job.lease_until == self.lease
            and job.lease_until > now()
            and job.cancel_version == self.cancel_version
            and service.controller_epoch == self.epoch
            and not service.handoff
            and service.status != "closed"
            and service.evidence_version == self.input_version
        )

    def guard(self):
        with SessionLocal() as db:
            job = db.get(Job, self.job_id)
            if not self.valid(db, job, db.get(Service, job.session_id) if job else None):
                raise StaleRun()

    def consume(self, kind):
        limits = {"model": 8, "tool": 8, "transition": 24}
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            if not self.valid(db, job, service):
                raise StaleRun()
            attempt = db.get(RunAttempt, self.attempt_id)
            count = attempt.counters.get(kind, 0)
            if count >= limits[kind]:
                raise BudgetExceeded(kind)
            attempt.counters = {**attempt.counters, kind: count + 1}

    def provider_usage(self, usage):
        with SessionLocal.begin() as db:
            attempt = db.get(RunAttempt, self.attempt_id)
            allowed = ("prompt_tokens", "completion_tokens", "total_tokens")
            tokens = {k: int(usage[k]) for k in allowed if isinstance(usage.get(k), int)}
            trace = usage.get("_traceweave")
            if isinstance(trace, dict):
                tokens.update(
                    {
                        key: trace[key]
                        for key in (
                            "model",
                            "status_code",
                            "protocol",
                            "role",
                            "latency_ms",
                            "candidate_only",
                        )
                        if key in trace
                    }
                )
            attempt.counters = {
                **attempt.counters,
                "provider_usage": [
                    *attempt.counters.get("provider_usage", []),
                    tokens,
                ],
            }

    def checkpoint(self, node, stage, state, *, graph_state=None):
        self.consume("transition")
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            if not self.valid(db, job, service):
                raise StaleRun()
            attempt = db.get(RunAttempt, self.attempt_id)
            snapshot = checkpoint_snapshot(
                node,
                state,
                graph_state,
                self.input_version,
            )
            attempt.checkpoint = snapshot
            sequence = (
                db.scalar(
                    select(func.max(NodeExecution.sequence)).where(
                        NodeExecution.attempt_id == self.attempt_id
                    )
                )
                or 0
            ) + 1
            execution = NodeExecution(
                attempt_id=self.attempt_id,
                sequence=sequence,
                node=node,
                stage=stage,
                status="running",
                state_ref=snapshot,
                state_sha256=sha(snapshot),
            )
            db.add(execution)
            job.public_stage = stage
            service.version += 1
            db.add(
                Event(
                    session_id=service.id,
                    actor="system",
                    kind="public_stage_changed",
                    detail=stage,
                    payload={
                        "run_id": job.id,
                        "run_version": job.run_version,
                        "public_stage": stage,
                        "state_version": service.version,
                    },
                )
            )
            append_decision_event(
                db,
                service.id,
                "node_started",
                {
                    "node_execution_id": execution.id,
                    "node": node,
                    "stage": stage,
                    "state_sha256": execution.state_sha256,
                },
                run_id=job.id,
                attempt_id=self.attempt_id,
            )
        emit_observation(
            name=f"node.{node}.started",
            as_type="event",
            input_data={"node": node, "stage": stage},
            metadata={"run_id": self.job_id, "attempt_id": self.attempt_id},
        )

    def complete(self, node, state=None, *, recovery=None, graph_state=None):
        state = state or {}
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            if not self.valid(db, job, service):
                raise StaleRun()
            execution = db.scalar(
                select(NodeExecution)
                .where(
                    NodeExecution.attempt_id == self.attempt_id,
                    NodeExecution.node == node,
                    NodeExecution.status == "running",
                )
                .order_by(NodeExecution.sequence.desc())
                .limit(1)
            )
            snapshot = checkpoint_snapshot(
                node,
                state,
                graph_state,
                self.input_version,
            )
            if execution:
                execution.status = "completed"
                execution.finished_at = now()
                execution.state_ref = snapshot
                execution.state_sha256 = sha(snapshot)
            attempt = db.get(RunAttempt, self.attempt_id)
            if graph_state is not None:
                attempt.checkpoint = snapshot
            if recovery:
                attempt.recovery = {
                    **recovery,
                    "input_version": self.input_version,
                    "graph_version": "bounded-agents.v2",
                }
            append_decision_event(
                db,
                service.id,
                "node_completed",
                {
                    "node_execution_id": execution.id if execution else None,
                    "node": node,
                    "state_sha256": sha(snapshot),
                    "recovery": recovery or {},
                },
                run_id=job.id,
                attempt_id=self.attempt_id,
            )
        emit_observation(
            name=f"node.{node}.completed",
            as_type="event",
            output={"status": "completed", "has_recovery": bool(recovery)},
            metadata={"run_id": self.job_id, "attempt_id": self.attempt_id},
        )

    def fail(self, error_code):
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            attempt = db.get(RunAttempt, self.attempt_id)
            if not attempt:
                return
            execution = db.scalar(
                select(NodeExecution)
                .where(
                    NodeExecution.attempt_id == self.attempt_id,
                    NodeExecution.status == "running",
                )
                .order_by(NodeExecution.sequence.desc())
                .limit(1)
            )
            if execution:
                execution.status = "failed"
                execution.error_code = error_code
                execution.finished_at = now()
            attempt.error_code = error_code
            append_decision_event(
                db,
                service.id,
                "attempt_failed",
                {
                    "node": execution.node if execution else None,
                    "error_code": error_code,
                },
                run_id=job.id,
                attempt_id=self.attempt_id,
            )

    def fail_node(self, node_prefix, error_code):
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            if not self.valid(db, job, service):
                raise StaleRun()
            execution = db.scalar(
                select(NodeExecution)
                .where(
                    NodeExecution.attempt_id == self.attempt_id,
                    NodeExecution.node.like(f"{node_prefix}%"),
                    NodeExecution.status == "running",
                )
                .order_by(NodeExecution.sequence.desc())
                .limit(1)
            )
            if execution:
                execution.status = "failed"
                execution.error_code = error_code
                execution.finished_at = now()
            append_decision_event(
                db,
                service.id,
                "node_failed",
                {
                    "node_execution_id": execution.id if execution else None,
                    "node": execution.node if execution else node_prefix,
                    "error_code": error_code,
                },
                run_id=job.id,
                attempt_id=self.attempt_id,
            )

    def lock(self, db):
        """Every writer locks service before run, matching all command transactions."""
        session_id = db.scalar(select(Job.session_id).where(Job.id == self.job_id))
        service = db.scalar(select(Service).where(Service.id == session_id).with_for_update())
        job = db.scalar(select(Job).where(Job.id == self.job_id).with_for_update())
        return service, job

    def manifest(self, db, status):
        import hashlib
        from pathlib import Path

        from app.config import get_settings
        from app.db import SOP, DecisionEvent, Document, RulePackage, ToolRun

        settings = get_settings()
        attempt = db.get(RunAttempt, self.attempt_id)
        job = db.get(Job, self.job_id)
        data_versions = sorted({s for s in db.scalars(select(Document.dataset_sha256)) if s})
        code = Path(__file__).parents[1]
        code_digest = sha(
            {
                str(p.relative_to(code)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(code.rglob("*.py"))
            }
        )
        manifest = {
            "schema_version": "2.0",
            "mode": "verified_recorded_replay",
            "redaction": "metadata_only_no_customer_content",
            "run_id": self.job_id,
            "attempt_id": self.attempt_id,
            "status": status,
            "error_code": attempt.error_code,
            "counters": attempt.counters,
            "recovery": attempt.recovery,
            "graph_version": "bounded-agents.v2",
            "state_schema": "graph-checkpoint.v1",
            "checkpoint_sha256": sha(attempt.checkpoint) if attempt.checkpoint else None,
            "prompt_versions": ["understand.v1", "expert-plan.v1", "knowledge-select.v1"],
            "model": settings.llm_model or "unconfigured",
            "understanding_model": (
                settings.llm_understand_model or settings.llm_model or "unconfigured"
            ),
            "policy_version": POLICY,
            "policy_sha256": POLICY_SHA,
            "rule_packages_sha256": sha(
                [
                    [p.id, p.name, p.version, p.sha256, p.effective_from.isoformat()]
                    for p in db.scalars(
                        select(RulePackage)
                        .where(RulePackage.state == "published")
                        .order_by(RulePackage.name, RulePackage.version)
                    )
                ]
            ),
            "dataset_sha256": data_versions,
            "code_sha256": code_digest,
            "sop_sha256": sha(
                [
                    [s.id, s.version, s.source_hashes, s.steps]
                    for s in db.scalars(
                        select(SOP).where(SOP.state == "published").order_by(SOP.id)
                    )
                ]
            ),
            "index": "product-filtered-local-hybrid.v1",
            "node_execution_count": db.scalar(
                select(func.count())
                .select_from(NodeExecution)
                .where(NodeExecution.attempt_id == self.attempt_id)
            )
            or 0,
            "tool_run_count": db.scalar(
                select(func.count())
                .select_from(ToolRun)
                .where(ToolRun.attempt_id == self.attempt_id)
            )
            or 0,
            "audit_chain_head": db.scalar(
                select(DecisionEvent.event_hash)
                .where(DecisionEvent.session_id == job.session_id)
                .order_by(DecisionEvent.id.desc())
                .limit(1)
            ),
            "environment_sha256": sha(
                {
                    "app_env": settings.app_env,
                    "vision": settings.llm_vision,
                    "model": settings.llm_model or "unconfigured",
                    "understanding_model": (
                        settings.llm_understand_model
                        or settings.llm_model
                        or "unconfigured"
                    ),
                    "order_mode": settings.order_integration_mode,
                    "order_configured": bool(settings.order_api_base_url),
                    "case_configured": bool(settings.case_api_base_url),
                    "gate_calibration_version": settings.gate_calibration_version,
                }
            ),
            "adapter": {
                "order": settings.order_integration_mode,
                "case": "external" if settings.case_api_base_url else "assisted",
            },
            "finished_at": now().isoformat(),
        }
        return {**manifest, "sha256": sha(manifest)}
