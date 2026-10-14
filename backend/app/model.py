"""Durable graph worker; submission always rechecks the current lease and controller."""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import or_, select

from app.agent.domain import cancel_runs, confirmed_product, invalidate_product
from app.agent.graph import execute_graph
from app.agent.provider import ProviderError
from app.agent.runtime import BudgetExceeded, Runtime, StaleRun
from app.config import get_settings
from app.db import Job, Message, RunAttempt, Service, SessionLocal, now, uid
from app.knowledge import retrieve
from app.service import active_lease, event, message

log = logging.getLogger(__name__)


def enqueue(db, service: Service, msg: Message, use_images: bool = False) -> None:
    if active_lease(service) or service.handoff:
        return
    cancel_runs(db, service)
    pn = confirmed_product(service.product)
    if pn:
        invalidate_product(db, service, pn, msg.id)
    job = Job(
        session_id=service.id,
        message_id=msg.id,
        controller_epoch=service.controller_epoch,
        use_images=use_images,
    )
    db.add(job)
    db.flush()
    from app.agent.domain import request_handoff
    from app.agent.graph import local_understanding

    signal = local_understanding(msg.content)
    if signal.safety or signal.human_requested:
        request_handoff(
            db,
            service,
            "请停止使用设备，等待工作人员安全处理"
            if signal.safety
            else "等待工作人员接手；你的问题和材料已保留",
        )
        return
    settings = get_settings()
    if not (settings.llm_api_key and settings.llm_model):
        sources = retrieve(db, msg.content, 3, service.product)
        message(
            db,
            service,
            "system",
            "AI 回复暂不可用。你的问题已保存，可查看检索到的官方资料，或请求工作人员协助。",
            sources,
        )
    service.next_action = "正在理解问题并核验下一步"


async def run_one() -> bool:
    with SessionLocal.begin() as db:
        eligible = or_(
            Job.state == "pending",
            (Job.state == "running") & (Job.lease_until < now()),
        )
        # Service is the serialization root shared with buyer/staff commands.
        service = db.scalar(
            select(Service)
            .where(Service.id.in_(select(Job.session_id).where(eligible)))
            .order_by(Service.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not service:
            return False
        job = db.scalar(
            select(Job)
            .where(Job.session_id == service.id, eligible)
            .order_by(Job.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not job:
            return False
        if (
            service.controller_epoch != job.controller_epoch
            or service.handoff
            or service.status == "closed"
        ):
            job.state = "superseded"
            return True
        recovery = {}
        if job.current_attempt_id:
            old = db.get(RunAttempt, job.current_attempt_id)
            if (
                old
                and old.recovery.get("resume_from") == "dispatch"
                and old.recovery.get("input_version") == service.evidence_version
                and old.recovery.get("graph_version") == "bounded-agents.v2"
                and service.agent_state.get("understanding")
            ):
                recovery = old.recovery
            if old and old.status == "running":
                old.status = "superseded"
                old.finished_at = now()
            job.run_version += 1
        job.state = "running"
        job.lease_until = now() + timedelta(seconds=180)
        attempt = RunAttempt(
            id=uid(),
            run_id=job.id,
            version=job.run_version,
            status="running",
            recovery=recovery,
        )
        db.add(attempt)
        job.current_attempt_id = attempt.id
        runtime = Runtime(
            job.id,
            attempt.id,
            job.lease_until,
            job.controller_epoch,
            job.cancel_version,
            service.evidence_version,
        )
        initial = {
            "session_id": service.id,
            "run_id": job.id,
            "attempt_id": attempt.id,
            "source_message_id": job.message_id,
        }
        if recovery:
            initial.update(
                {
                    "resume_from": "dispatch",
                    "understanding": service.agent_state["understanding"],
                    "stop": False,
                }
            )
        event(
            db,
            service,
            "system",
            "run_status_changed",
            "开始处理",
            payload={"run_id": job.id, "run_version": job.run_version, "run_status": "running"},
        )
    failed = False
    try:
        result = await execute_graph(runtime, initial)
        if result.get("stop"):
            archive_stopped(runtime)
            return True
    except StaleRun:
        archive_stopped(runtime)
        return True
    except Exception as exc:
        failed = True
        error_code = (
            "PROVIDER_ERROR"
            if isinstance(exc, ProviderError)
            else "BUDGET_EXCEEDED"
            if isinstance(exc, BudgetExceeded)
            else f"UNHANDLED_{type(exc).__name__.upper()}"
        )
        runtime.fail(error_code)
        if isinstance(exc, (ProviderError, BudgetExceeded)):
            log.warning("Graph attempt failed: %s (%s)", runtime.attempt_id, error_code)
        else:
            log.exception("Graph attempt failed: %s (%s)", runtime.attempt_id, error_code)
    with SessionLocal.begin() as db:
        service = db.scalar(
            select(Service).where(Service.id == initial["session_id"]).with_for_update()
        )
        job = db.scalar(select(Job).where(Job.id == runtime.job_id).with_for_update())
        latest = db.scalar(
            select(Message.id)
            .where(
                Message.session_id == service.id,
                Message.role == "buyer",
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        )
        if not runtime.valid(db, job, service) or latest != job.message_id:
            attempt = db.get(RunAttempt, runtime.attempt_id)
            if attempt:
                if attempt.status == "running":
                    attempt.status = "superseded"
                    attempt.finished_at = now()
                attempt.manifest = runtime.manifest(db, attempt.status)
            return True
        attempt = db.get(RunAttempt, runtime.attempt_id)
        if failed:
            answer = "AI 暂时无法完成处理。消息和进度已保存，可以重试此轮处理或请求工作人员协助。"
            citations = []
            service.next_action = "重试此轮处理，或请求工作人员协助"
            service.agent_state = {**service.agent_state, "action_card": None, "response": None}
        else:
            response = service.agent_state.get("response")
            if not response:
                return True
            answer = response["content"]
            citations = service.agent_state.get("citations", [])
            service.next_action = answer
        configured = bool(get_settings().llm_api_key and get_settings().llm_model)
        message(db, service, "system" if failed or not configured else "ai", answer, citations)
        service.status = "waiting_user"
        service.conversation_status = "waiting_user"
        job.state = "failed" if failed else "completed"
        job.public_stage = "finished" if failed else "waiting_user"
        attempt.status = job.state
        attempt.finished_at = now()
        attempt.manifest = runtime.manifest(db, job.state)
        event(
            db,
            service,
            "system",
            "run_status_changed",
            "处理失败" if failed else "本轮处理已结束",
            payload={"run_id": job.id, "run_version": job.run_version, "run_status": job.state},
        )
    return True


def archive_stopped(runtime):
    with SessionLocal.begin() as db:
        service, job = runtime.lock(db)
        attempt = db.get(RunAttempt, runtime.attempt_id)
        if attempt:
            if attempt.status == "running":
                attempt.status = "superseded"
                attempt.finished_at = now()
            if job.current_attempt_id == attempt.id and job.state == "running":
                job.state = "superseded"
                job.public_stage = "waiting_human" if service.handoff else "finished"
            attempt.manifest = runtime.manifest(db, attempt.status)


async def worker() -> None:
    while True:
        try:
            expire_human_leases()
            worked = await run_one()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Graph worker unavailable")
            worked = False
        if not worked:
            await asyncio.sleep(1)


def expire_human_leases():
    with SessionLocal.begin() as db:
        rows = db.scalars(
            select(Service)
            .where(
                Service.assignee.is_not(None),
                Service.lease_until < now(),
                Service.status != "closed",
            )
            .with_for_update(skip_locked=True)
        )
        for service in rows:
            service.assignee = None
            service.lease_until = None
            service.handoff = True
            service.handoff_status = "queued"
            service.controller_epoch += 1
            service.next_action = "工作人员接管已到期，已交回人工队列"
            event(db, service, "system", "handoff_lease_expired", service.next_action)
