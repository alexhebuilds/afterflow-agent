"""Registered tool execution with durable runs, deadlines, retries and circuit breaking."""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from time import monotonic
from urllib.parse import quote

import httpx
from sqlalchemy import func, select, text

from app import vector_store
from app.agent.audit import append_decision_event
from app.agent.mcp_gateway import MCPRemoteClient
from app.agent.observability import emit_observation
from app.agent.tool_registry import get_tool
from app.agent.domain import evaluate, find_sops, grant_for, lookup_order, sha
from app.agent.schemas import (
    DiagnosticHypothesis,
    ExternalCaseResult,
    KnowledgeResult,
    OrderResult,
    RuleDecision,
)
from app.catalog import CatalogUnavailable, enrich_resource_reference
from app.config import get_settings
from app.db import Service, ServiceCase, SessionLocal, Task, ToolRun, now
from app.knowledge import SUPPORT_THRESHOLD_BPS, detect_conflicts, retrieve_with_diagnostics
from app.knowledge_release import active_projection, sop_hash
from app.video_recommendation import (
    recommend_official_documents,
    recommend_official_videos,
)


class ToolExecutionError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def _deadline(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _safe_summary(value: dict) -> dict:
    summary = {"fields": sorted(value)}
    for key in ("agent_role", "product", "action", "task_id", "line_id"):
        if key in value and value[key] is not None:
            summary[key] = value[key]
    for key in ("order_ref", "grant_id", "query"):
        if key in value and value[key]:
            summary[f"{key}_sha256"] = hashlib.sha256(str(value[key]).encode()).hexdigest()
    return summary


def _lock_idempotency(db, key: str) -> None:
    lock = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})


def _parse_result(role: str, payload: dict):
    return {
        "order": OrderResult,
        "knowledge": KnowledgeResult,
        "rule": RuleDecision,
    }[role].model_validate(payload)


def _circuit_open(tool_id: str) -> bool:
    settings = get_settings()
    since = now() - timedelta(seconds=settings.tool_circuit_window_seconds)
    with SessionLocal() as db:
        failures = db.scalar(
            select(func.count())
            .select_from(ToolRun)
            .where(
                ToolRun.tool_id == tool_id,
                ToolRun.status == "failed",
                ToolRun.finished_at >= since,
            )
        )
    return (failures or 0) >= settings.tool_circuit_failure_threshold


def build_diagnostic_hypotheses(product: str, query: str, sources: list[dict], sops) -> list:
    source_refs = list(dict.fromkeys(source["id"] for source in sources if source.get("id")))
    hypotheses = []
    for index, sop in enumerate(sops[:8]):
        supporting_refs = list(dict.fromkeys([*sop.source_ids, *source_refs]))[:20]
        first_step = sop.steps[0] if sop.steps else {}
        conditions = [
            f"{condition['field']} {condition['operator']} {condition.get('value')}"
            for condition in first_step.get("preconditions", [])
        ]
        conditions.append("当前步骤结果尚未验证")
        hypotheses.append(
            DiagnosticHypothesis(
                hypothesis_id=f"hyp-{sha([product, query, sop.id, sop.version])[:24]}",
                title=f"按《{sop.title}》验证当前症状路径",
                product=product,
                symptom_summary=query[:1000],
                sop_refs=[sop.id],
                status="open",
                supporting_evidence_refs=supporting_refs,
                unverified_conditions=list(dict.fromkeys(conditions))[:20],
                rank_score=max(1000, 9000 - index * 750),
                score_kind="rank_score",
                next_test_ids=[f"{sop.id}:{sop.version}:0"] if sop.steps else [],
            )
        )
    if not hypotheses and source_refs:
        hypotheses.append(
            DiagnosticHypothesis(
                hypothesis_id=f"hyp-{sha([product, query, source_refs])[:24]}",
                title="检索资料与当前症状的适用性待验证",
                product=product,
                symptom_summary=query[:1000],
                status="open",
                supporting_evidence_refs=source_refs[:20],
                unverified_conditions=["缺少已发布且适用的可执行 SOP"],
                rank_score=4000,
                score_kind="rank_score",
            )
        )
    return hypotheses


HYBRID_RETRIEVAL_MODE = "bm25+bge-m3+rrf"
HYBRID_VECTOR_KIND = "bge-m3-chroma"
HYBRID_INDEX_VERSION = "published-content.bm25.bge-m3.hybrid.v1"
RRF_K = 60


def _hybrid_retrieve(db, query: str, product: str = "", limit: int = 5) -> dict:
    """混合检索：BM25（词汇）与 bge-m3 + Chroma（语义）两路召回后按 RRF 融合。

    向量库不可用时降级为纯 BM25，不影响知识检索主链路。
    """
    lexical = retrieve_with_diagnostics(db, query, limit=limit, product=product)
    if lexical["retrieval_status"] == "conflict":
        return {
            **lexical,
            "retrieval_mode": HYBRID_RETRIEVAL_MODE,
            "vector_kind": HYBRID_VECTOR_KIND,
        }
    projection = active_projection(db)
    try:
        semantic = vector_store.query(query, limit=limit, product=product)
    except Exception:
        semantic = []
    semantic = [
        source
        for source in semantic
        if projection.allows(
            "document",
            str(source.get("document_id") or ""),
            str(source.get("content_sha256") or source.get("sha256") or ""),
        )
    ]
    merged: dict[str, dict] = {}
    rejected_ids: set[str] = set()
    for rank, source in enumerate(lexical["sources"], start=1):
        merged[str(source["id"])] = {"_rrf": 1.0 / (RRF_K + rank), "source": source}
    for rank, source in enumerate(semantic, start=1):
        try:
            source = enrich_resource_reference(source)
        except CatalogUnavailable:
            pass
        key = str(source["id"])
        cosine = source.get("score", 0.0)
        if key in merged:
            merged[key]["_rrf"] += 1.0 / (RRF_K + rank)
            retrieval = merged[key]["source"]["retrieval"]
            retrieval.update(
                {
                    "mode": HYBRID_RETRIEVAL_MODE,
                    "vector_kind": HYBRID_VECTOR_KIND,
                    "index_version": HYBRID_INDEX_VERSION,
                    "vector_cosine": round(cosine, 8),
                }
            )
            continue
        support_bps = int(min(1.0, cosine) * 10000)
        if support_bps < SUPPORT_THRESHOLD_BPS:
            rejected_ids.add(key)
            continue
        source["confidence"] = round(support_bps / 10000, 4)
        source["retrieval"] = {
            "mode": HYBRID_RETRIEVAL_MODE,
            "vector_kind": HYBRID_VECTOR_KIND,
            "index_version": HYBRID_INDEX_VERSION,
            "bm25_score": 0.0,
            "vector_cosine": round(cosine, 8),
            "rrf_score": round(1.0 / (RRF_K + rank), 8),
            "rerank_score": round(1.0 / (RRF_K + rank) + 0.15 * cosine, 8),
        }
        source["support_bps"] = support_bps
        source["support_status"] = "supported"
        merged[key] = {"_rrf": 1.0 / (RRF_K + rank), "source": source}
    ranked = sorted(
        merged.values(),
        key=lambda item: (-item["_rrf"], str(item["source"]["id"])),
    )
    sources = [item["source"] for item in ranked[:limit]]
    conflict_groups, conflicting_ids = detect_conflicts(sources)
    if conflict_groups:
        sources = [source for source in sources if str(source["id"]) in conflicting_ids]
    return {
        "found": bool(sources),
        "retrieval_status": (
            "conflict" if conflict_groups else "answerable" if sources else "no_answer"
        ),
        "sources": sources,
        "retrieval_mode": HYBRID_RETRIEVAL_MODE,
        "vector_kind": HYBRID_VECTOR_KIND,
        "index_version": projection.index_version,
        "manifest_sha256": projection.manifest_sha256,
        "index_released": projection.released,
        "support_threshold_bps": SUPPORT_THRESHOLD_BPS,
        "candidate_count": (
            len(ranked) + len(rejected_ids) + lexical["rejected_unsupported"]
        ),
        "rejected_unsupported": lexical["rejected_unsupported"] + len(rejected_ids),
        "conflict_groups": conflict_groups,
    }


def parse_external_order_payload(payload: dict, *, grant_id: str, observed_at: str) -> OrderResult:
    if not isinstance(payload, dict):
        raise ToolExecutionError("ORDER_SCHEMA_INVALID")
    normalized = dict(payload)
    normalized.setdefault("status", "found")
    normalized.setdefault("grant_id", grant_id)
    normalized.setdefault("observed_at", observed_at)
    try:
        return OrderResult.model_validate(normalized)
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError("ORDER_SCHEMA_INVALID") from exc


async def _external_order(binding) -> OrderResult:
    settings = get_settings()
    with SessionLocal() as db:
        service = db.get(Service, binding.session_id)
        grant = grant_for(db, service, binding.task_input.order_ref)
        if not grant or grant.id != binding.task_input.grant_id:
            return OrderResult(
                status="verification_required",
                grant_id=binding.task_input.grant_id,
                lines=[],
                observed_at=now().isoformat(),
            )
    if not settings.order_api_base_url:
        raise ToolExecutionError("ORDER_INTEGRATION_NOT_CONFIGURED")
    url = (
        f"{settings.order_api_base_url.rstrip('/')}/orders/"
        f"{quote(binding.task_input.order_ref, safe='')}"
    )
    headers = {
        "Authorization": f"Bearer {settings.order_api_token}",
        "X-Request-ID": binding.delegation_id,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout) as client:
            response = await client.get(url, headers=headers)
    except httpx.TransportError as exc:
        raise ToolExecutionError("ORDER_TRANSPORT_ERROR", retryable=True) from exc
    if response.status_code == 429 or response.status_code >= 500:
        raise ToolExecutionError(f"ORDER_HTTP_{response.status_code}", retryable=True)
    if response.status_code == 404:
        return OrderResult(
            status="not_found",
            grant_id=binding.task_input.grant_id,
            lines=[],
            observed_at=now().isoformat(),
        )
    if response.status_code >= 400:
        raise ToolExecutionError(f"ORDER_HTTP_{response.status_code}")
    try:
        return parse_external_order_payload(
            response.json(),
            grant_id=binding.task_input.grant_id,
            observed_at=now().isoformat(),
        )
    except ValueError as exc:
        raise ToolExecutionError("ORDER_SCHEMA_INVALID") from exc


async def _execute(binding, tool_id: str):
    role = binding.task_input.agent_role
    definition = get_tool(tool_id)
    if definition.transport == "mcp":
        from app.config import get_settings

        client = MCPRemoteClient(get_settings().mcp_server_url, timeout=definition.timeout_seconds, token=get_settings().mcp_server_token)
        return _parse_result(role, await client.call(definition, binding.task_input.model_dump()))
    settings = get_settings()
    if role == "order":
        if tool_id not in {"lookup_order", "lookup_logistics"}:
            raise ToolExecutionError("TOOL_ROLE_MISMATCH")
        if settings.order_integration_mode == "external":
            return await _external_order(binding)
        if settings.order_integration_mode == "disabled":
            return OrderResult(
                status="error",
                grant_id=binding.task_input.grant_id,
                lines=[],
                observed_at=now().isoformat(),
            )
        with SessionLocal() as db:
            service = db.get(Service, binding.session_id)
            return OrderResult(
                **lookup_order(
                    db,
                    service,
                    binding.task_input.grant_id,
                    binding.task_input.order_ref,
                )
            )
    if role == "knowledge":
        if tool_id != "retrieve_knowledge":
            raise ToolExecutionError("TOOL_ROLE_MISMATCH")
        with SessionLocal() as db:
            projection = active_projection(db)
            retrieval = _hybrid_retrieve(
                db,
                binding.task_input.query,
                product=binding.task_input.product,
            )
            sources = retrieval["sources"]
            sops = find_sops(
                db,
                binding.task_input.product,
                binding.task_input.query,
                db.get(Service, binding.session_id),
            )
            sops = [sop for sop in sops if projection.allows("sop", sop.id, sop_hash(sop))]
            task = db.get(Task, binding.service_task_id)
            resources = []
            if binding.task_input.product_id:
                try:
                    resources = [
                        *recommend_official_documents(
                            binding.task_input.product_id,
                            binding.task_input.query,
                            binding.task_input.locale,
                        ),
                        *recommend_official_videos(
                            binding.task_input.product_id,
                            binding.task_input.query,
                            binding.task_input.locale,
                        ),
                    ]
                except CatalogUnavailable:
                    resources = []
            source_resource_ids = {
                str(source.get("resource_id") or source.get("document_id") or "")
                for source in sources
            }
            resources = [
                resource
                for resource in resources
                if str(resource.get("id") or "") not in source_resource_ids
            ]
            retrieval_status = retrieval["retrieval_status"]
            found = bool(retrieval["found"] or sops)
            if retrieval_status != "conflict":
                retrieval_status = "answerable" if found else "no_answer"
            return KnowledgeResult(
                status=(
                    "conflict"
                    if retrieval_status == "conflict"
                    else "supported"
                    if found
                    else "no_answer"
                ),
                retrieval_status=retrieval_status,
                found=found,
                product=binding.task_input.product,
                sources=sources,
                resources=resources,
                sop_id=sops[0].id if sops else None,
                source_ids=[source["id"] for source in sources],
                hypotheses=build_diagnostic_hypotheses(
                    binding.task_input.product,
                    binding.task_input.query,
                    sources,
                    sops,
                )
                if task and task.kind == "troubleshoot"
                else [],
                retrieval_mode=retrieval["retrieval_mode"],
                vector_kind=retrieval["vector_kind"],
                index_version=retrieval["index_version"],
                manifest_sha256=retrieval["manifest_sha256"],
                index_released=retrieval["index_released"],
                support_threshold_bps=retrieval["support_threshold_bps"],
                candidate_count=retrieval["candidate_count"],
                rejected_unsupported=retrieval["rejected_unsupported"],
                conflict_groups=retrieval["conflict_groups"],
            )
    if role == "rule":
        if tool_id not in {
            "evaluate_case_eligibility",
            "check_warranty",
            "validate_dealer",
        }:
            raise ToolExecutionError("TOOL_ROLE_MISMATCH")
        with SessionLocal.begin() as db:
            service = db.get(Service, binding.session_id)
            task = db.get(Task, binding.service_task_id)
            return evaluate(db, service, task)
    raise ToolExecutionError("UNKNOWN_AGENT_ROLE")


async def execute_agent_tool(runtime, binding, tool_id: str):
    if tool_id not in binding.allowed_tool_ids:
        raise ToolExecutionError("TOOL_NOT_ALLOWED")
    deadline = _deadline(binding.deadline_at)
    if now() >= deadline:
        raise ToolExecutionError("TOOL_DEADLINE_EXCEEDED")
    runtime.guard()
    idempotency_key = "agent:" + sha(
        [
            binding.parent_run_id,
            binding.service_task_id,
            binding.input_hash,
            tool_id,
        ]
    )
    started = monotonic()
    with SessionLocal.begin() as db:
        _lock_idempotency(db, idempotency_key)
        existing = db.scalar(
            select(ToolRun).where(ToolRun.idempotency_key == idempotency_key).with_for_update()
        )
        if existing and existing.status == "completed":
            result = _parse_result(binding.task_input.agent_role, existing.output_payload)
            return result, existing.id
        if existing:
            record = existing
            record.attempt_id = runtime.attempt_id
            record.delegation_id = binding.delegation_id
            record.status = "running"
            record.error_code = None
            record.deadline_at = deadline
            record.started_at = now()
            record.finished_at = None
        else:
            record = ToolRun(
                attempt_id=runtime.attempt_id,
                delegation_id=binding.delegation_id,
                session_id=binding.session_id,
                tool_id=tool_id,
                status="running",
                input_hash=binding.input_hash,
                input_summary=_safe_summary(binding.task_input.model_dump()),
                idempotency_key=idempotency_key,
                deadline_at=deadline,
            )
            db.add(record)
            db.flush()
        tool_run_id = record.id
        append_decision_event(
            db,
            binding.session_id,
            "tool_started",
            {
                "tool_run_id": record.id,
                "tool_id": tool_id,
                "input_hash": binding.input_hash,
                "deadline_at": deadline.isoformat(),
            },
            run_id=binding.parent_run_id,
            attempt_id=runtime.attempt_id,
            delegation_id=binding.delegation_id,
        )

    if _circuit_open(tool_id):
        error = ToolExecutionError("TOOL_CIRCUIT_OPEN")
        await _finish_failed(runtime, binding, tool_run_id, error, started)
        raise error

    settings = get_settings()
    error = None
    max_attempts = max(1, settings.tool_max_attempts)
    attempt = 0
    for attempt in range(1, max_attempts + 1):
        if now() >= deadline:
            error = ToolExecutionError("TOOL_DEADLINE_EXCEEDED")
            break
        try:
            result = await _execute(binding, tool_id)
            runtime.guard()
            if now() >= deadline:
                raise ToolExecutionError("TOOL_DEADLINE_EXCEEDED")
            with SessionLocal.begin() as db:
                record = db.get(ToolRun, tool_run_id)
                payload = result.model_dump()
                record.status = "completed"
                record.output_payload = payload
                record.output_hash = sha(payload)
                record.error_code = None
                record.attempts = attempt
                record.finished_at = now()
                record.duration_ms = int((monotonic() - started) * 1000)
                append_decision_event(
                    db,
                    binding.session_id,
                    "tool_completed",
                    {
                        "tool_run_id": record.id,
                        "tool_id": tool_id,
                        "output_hash": record.output_hash,
                        "attempts": attempt,
                        "duration_ms": record.duration_ms,
                    },
                    run_id=binding.parent_run_id,
                    attempt_id=runtime.attempt_id,
                    delegation_id=binding.delegation_id,
                )
            return result, tool_run_id
        except ToolExecutionError as exc:
            error = exc
            if not exc.retryable or attempt >= max_attempts:
                break
        except Exception as exc:
            error = ToolExecutionError("TOOL_INTERNAL_ERROR")
            error.__cause__ = exc
            break
        await asyncio.sleep(settings.tool_retry_base_seconds * (2 ** (attempt - 1)))

    await _finish_failed(runtime, binding, tool_run_id, error, started, attempt)
    raise error


async def _finish_failed(runtime, binding, tool_run_id, error, started, attempts=1):
    with SessionLocal.begin() as db:
        record = db.get(ToolRun, tool_run_id)
        record.status = "failed"
        record.error_code = error.code
        record.attempts = max(1, attempts)
        record.finished_at = now()
        record.duration_ms = int((monotonic() - started) * 1000)
        append_decision_event(
            db,
            binding.session_id,
            "tool_failed",
            {
                "tool_run_id": record.id,
                "tool_id": record.tool_id,
                "error_code": error.code,
                "attempts": record.attempts,
                "duration_ms": record.duration_ms,
            },
            run_id=binding.parent_run_id,
            attempt_id=runtime.attempt_id,
            delegation_id=binding.delegation_id,
        )


async def execute_case_tool(
    service_id: str,
    case_id: str,
    tool_id: str,
    *,
    actor: str,
) -> tuple[dict, str]:
    if tool_id not in {"submit_case", "sync_case"}:
        raise ToolExecutionError("TOOL_NOT_ALLOWED")
    settings = get_settings()
    if not settings.case_api_base_url:
        raise ToolExecutionError("CASE_INTEGRATION_NOT_CONFIGURED")
    with SessionLocal() as db:
        case = db.get(ServiceCase, case_id)
        if not case or case.session_id != service_id:
            raise ToolExecutionError("CASE_NOT_FOUND")
        if tool_id == "sync_case" and not case.result.get("external_case_ref"):
            raise ToolExecutionError("EXTERNAL_CASE_NOT_SUBMITTED")
        input_payload = {
            "case_ref": case.case_ref,
            "action_type": case.snapshot["action_type"],
            "product": case.snapshot["product"],
            "order_ref": case.snapshot.get("order_ref"),
            "line_id": case.snapshot.get("line_id"),
            "address_ref": (case.snapshot.get("address") or {}).get("address_ref"),
            "address_version": (case.snapshot.get("address") or {}).get("version"),
            "sn_suffix": (f"***{case.snapshot['sn'][-4:]}" if case.snapshot.get("sn") else None),
            "evidence_refs": case.snapshot.get("evidence_refs", []),
        }
        if tool_id == "sync_case":
            input_payload = {
                "external_case_ref": case.result["external_case_ref"],
                "case_version": case.version,
            }
        idempotency_key = "case:" + sha(
            [
                case.entitlement_key,
                tool_id,
                case.version if tool_id == "sync_case" else case.snapshot["rule"],
            ]
        )
    deadline = now() + timedelta(seconds=max(settings.tool_timeout, 1) * settings.tool_max_attempts)
    with SessionLocal.begin() as db:
        _lock_idempotency(db, idempotency_key)
        existing = db.scalar(
            select(ToolRun).where(ToolRun.idempotency_key == idempotency_key).with_for_update()
        )
        if existing and existing.status == "completed":
            return existing.output_payload, existing.id
        if existing:
            record = existing
            record.status = "running"
            record.error_code = None
            record.started_at = now()
            record.finished_at = None
        else:
            record = ToolRun(
                session_id=service_id,
                case_id=case_id,
                tool_id=tool_id,
                status="running",
                input_hash=sha(input_payload),
                input_summary=_safe_summary(input_payload),
                idempotency_key=idempotency_key,
                deadline_at=deadline,
            )
            db.add(record)
            db.flush()
        tool_run_id = record.id
        append_decision_event(
            db,
            service_id,
            "tool_started",
            {
                "tool_run_id": record.id,
                "tool_id": tool_id,
                "input_hash": record.input_hash,
                "deadline_at": deadline.isoformat(),
            },
            actor=actor,
        )

    if _circuit_open(tool_id):
        await _finish_case_tool(
            service_id,
            tool_run_id,
            tool_id,
            actor,
            error=ToolExecutionError("TOOL_CIRCUIT_OPEN"),
        )
        raise ToolExecutionError("TOOL_CIRCUIT_OPEN")

    error = None
    started = monotonic()
    max_attempts = max(1, settings.tool_max_attempts)
    attempt = 0
    for attempt in range(1, max_attempts + 1):
        try:
            if now() >= deadline:
                raise ToolExecutionError("TOOL_DEADLINE_EXCEEDED")
            headers = {
                "Authorization": f"Bearer {settings.case_api_token}",
                "Idempotency-Key": idempotency_key,
                "X-Request-ID": tool_run_id,
            }
            async with httpx.AsyncClient(timeout=settings.tool_timeout) as client:
                if tool_id == "submit_case":
                    response = await client.post(
                        f"{settings.case_api_base_url.rstrip('/')}/cases",
                        headers=headers,
                        json=input_payload,
                    )
                else:
                    reference = quote(input_payload["external_case_ref"], safe="")
                    response = await client.get(
                        f"{settings.case_api_base_url.rstrip('/')}/cases/{reference}",
                        headers=headers,
                    )
            if response.status_code == 429 or response.status_code >= 500:
                raise ToolExecutionError(
                    f"CASE_HTTP_{response.status_code}",
                    retryable=True,
                )
            if response.status_code >= 400:
                raise ToolExecutionError(f"CASE_HTTP_{response.status_code}")
            if now() >= deadline:
                raise ToolExecutionError("TOOL_DEADLINE_EXCEEDED")
            payload = ExternalCaseResult.model_validate(response.json()).model_dump(mode="json")
            status = payload["status"]
            if tool_id == "submit_case" and status == "completed":
                raise ToolExecutionError("CASE_PREMATURE_COMPLETION")
            if status == "completed" and not (
                payload.get("provider_event_id") and payload.get("verified_at")
            ):
                raise ToolExecutionError("CASE_COMPLETION_UNVERIFIED")
            duration_ms = int((monotonic() - started) * 1000)
            with SessionLocal.begin() as db:
                record = db.get(ToolRun, tool_run_id)
                record.status = "completed"
                record.output_payload = payload
                record.output_hash = sha(payload)
                record.attempts = attempt
                record.finished_at = now()
                record.duration_ms = duration_ms
                append_decision_event(
                    db,
                    service_id,
                    "tool_completed",
                    {
                        "tool_run_id": record.id,
                        "tool_id": tool_id,
                        "output_hash": record.output_hash,
                        "attempts": attempt,
                        "duration_ms": duration_ms,
                    },
                    actor=actor,
                )
            return payload, tool_run_id
        except httpx.TransportError as exc:
            error = ToolExecutionError("CASE_TRANSPORT_ERROR", retryable=True)
            error.__cause__ = exc
        except (ValueError, TypeError) as exc:
            error = ToolExecutionError("CASE_SCHEMA_INVALID")
            error.__cause__ = exc
        except ToolExecutionError as exc:
            error = exc
        if not error.retryable or attempt >= max_attempts:
            break
        await asyncio.sleep(settings.tool_retry_base_seconds * (2 ** (attempt - 1)))
    await _finish_case_tool(
        service_id,
        tool_run_id,
        tool_id,
        actor,
        error=error,
        attempts=attempt,
        duration_ms=int((monotonic() - started) * 1000),
    )
    raise error


async def _finish_case_tool(
    service_id,
    tool_run_id,
    tool_id,
    actor,
    *,
    error,
    attempts=1,
    duration_ms=0,
):
    with SessionLocal.begin() as db:
        record = db.get(ToolRun, tool_run_id)
        record.status = "failed"
        record.error_code = error.code
        record.attempts = attempts
        record.finished_at = now()
        record.duration_ms = duration_ms
        append_decision_event(
            db,
            service_id,
            "tool_failed",
            {
                "tool_run_id": record.id,
                "tool_id": tool_id,
                "error_code": error.code,
                "attempts": attempts,
                "duration_ms": duration_ms,
            },
            actor=actor,
        )
