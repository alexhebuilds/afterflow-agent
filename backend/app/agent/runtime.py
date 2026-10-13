"""Harness leases, shared counters, public stages and immutable attempt history."""

from sqlalchemy import select

from app.agent.domain import POLICY, POLICY_SHA, sha
from app.db import Event, Job, RunAttempt, Service, SessionLocal, now


class StaleRun(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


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
            attempt.counters = {
                **attempt.counters,
                "provider_usage": [
                    *attempt.counters.get("provider_usage", []),
                    tokens,
                ],
            }

    def checkpoint(self, node, stage, state):
        self.consume("transition")
        with SessionLocal.begin() as db:
            service, job = self.lock(db)
            if not self.valid(db, job, service):
                raise StaleRun()
            attempt = db.get(RunAttempt, self.attempt_id)
            attempt.checkpoint = {"node": node, "state": state, "at": now().isoformat()}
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
        from app.db import SOP, Document

        settings = get_settings()
        attempt = db.get(RunAttempt, self.attempt_id)
        data_versions = sorted({s for s in db.scalars(select(Document.dataset_sha256)) if s})
        code = Path(__file__).parents[1]
        code_digest = sha(
            {
                str(p.relative_to(code)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(code.rglob("*.py"))
            }
        )
        manifest = {
            "schema_version": "1.0",
            "mode": "recorded_replay",
            "redaction": "metadata_only_no_customer_content",
            "run_id": self.job_id,
            "attempt_id": self.attempt_id,
            "status": status,
            "counters": attempt.counters,
            "graph_version": "bounded-agents.v1",
            "state_schema": "agent-state.v1",
            "prompt_versions": ["understand.v1", "expert-plan.v1", "knowledge-select.v1"],
            "model": settings.llm_model or "unconfigured",
            "policy_version": POLICY,
            "policy_sha256": POLICY_SHA,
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
            "index": "product-filtered-lexical.v1",
            "environment_sha256": sha(
                {
                    "app_env": settings.app_env,
                    "vision": settings.llm_vision,
                    "model": settings.llm_model or "unconfigured",
                }
            ),
            "adapter": "assisted.v1",
            "finished_at": now().isoformat(),
        }
        return {**manifest, "sha256": sha(manifest)}
