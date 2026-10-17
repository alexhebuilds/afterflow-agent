"""Production-boundary tests for gates, tools, governance, recovery and audit."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from test_agent import authorized_service, confirm_body, process, ready_proposal
from test_api import act, create, identify, post, source

from app.agent.audit import verify_chain
from app.agent.domain import put_fact
from app.agent.gating import assess_gate
from app.agent.provider import structured
from app.agent.schemas import ExpertPlan, KnowledgeResult
from app.agent.tools import _hybrid_retrieve
from app.config import get_settings
from app.db import (
    DecisionEvent,
    Delegation,
    GateDecision,
    Job,
    NodeExecution,
    RuleRun,
    RunAttempt,
    Service,
    SessionLocal,
    Task,
    ToolRun,
    uid,
)
from app.knowledge import retrieve_with_diagnostics
from app.main import app
from app.model import run_one


def test_knowledge_result_found_status_contract():
    supported = KnowledgeResult(
        status="supported",
        found=True,
        product="T2080",
        sop_id="sop-filter",
    )
    assert supported.found is True
    assert supported.sources == []

    no_answer = KnowledgeResult(status="no_answer", found=False, product="T2080")
    assert no_answer.found is False

    legacy_supported = KnowledgeResult(
        status="supported",
        product="T2080",
        sop_id="sop-filter",
    )
    assert legacy_supported.found is True

    with pytest.raises(ValueError, match="supported knowledge result must be found"):
        KnowledgeResult(status="supported", found=False, product="T2080")
    with pytest.raises(ValueError, match="no_answer knowledge result cannot be found"):
        KnowledgeResult(status="no_answer", found=True, product="T2080")


def test_empty_answer_retrieval_has_stable_diagnostics():
    with SessionLocal() as db:
        result = retrieve_with_diagnostics(db, "filter", product="T2080")
    assert result["found"] is False
    assert result["sources"] == []
    assert result["candidate_count"] == 0
    assert result["rejected_unsupported"] == 0


def test_hybrid_retrieval_rejects_low_support_semantic_candidate(monkeypatch):
    monkeypatch.setattr(
        "app.agent.tools.retrieve_with_diagnostics",
        lambda *_args, **_kwargs: {
            "found": False,
            "retrieval_status": "no_answer",
            "sources": [],
            "rejected_unsupported": 0,
        },
    )
    monkeypatch.setattr(
        "app.agent.tools.active_projection",
        lambda _db: SimpleNamespace(
            allows=lambda *_args: True,
            index_version="test-index",
            manifest_sha256="a" * 64,
            released=True,
        ),
    )
    monkeypatch.setattr(
        "app.agent.tools.vector_store.query",
        lambda *_args, **_kwargs: [{"id": "weak", "score": 0.05}],
    )

    result = _hybrid_retrieve(None, "unrelated")

    assert result["found"] is False
    assert result["sources"] == []
    assert result["candidate_count"] == 1
    assert result["rejected_unsupported"] == 1


def test_tool_gate_rule_node_and_hash_chain_are_persisted(client):
    service, _staff = ready_proposal(client)
    with SessionLocal() as db:
        tool_runs = list(db.scalars(select(ToolRun)))
        assert tool_runs
        assert all(run.status == "completed" and run.output_hash for run in tool_runs)
        assert any(
            run.id in result.get("tool_run_refs", [])
            for run in tool_runs
            for result in (
                delegation.result
                for delegation in db.scalars(select(Delegation))
                if delegation.result
            )
        )
        assert db.scalar(select(GateDecision)).decision == "allow"
        assert db.scalar(select(RuleRun)).output_hash
        nodes = list(db.scalars(select(NodeExecution)))
        assert nodes
        assert all(node.status == "completed" for node in nodes)
        audit = list(db.scalars(select(DecisionEvent).order_by(DecisionEvent.id)))
        assert verify_chain(audit)
    staff = TestClient(app)
    identify(staff, "seller")
    archive = staff.get(
        f"/api/services/{service['service_ref']}/runs/{service['run']['run_id']}/archive"
    ).json()
    assert archive["mode"] == "verified_recorded_replay"
    assert archive["audit_chain"]["verified"] is True
    assert archive["tool_runs"]
    assert archive["rule_runs"]
    assert archive["gate_decisions"]


def test_high_model_score_cannot_bypass_confirmation_or_verified_source():
    with SessionLocal.begin() as db:
        service = Service(owner="gate-owner", title="gate test")
        db.add(service)
        db.flush()
        task = Task(
            session_id=service.id,
            kind="after_sales",
            title="换货",
            detail="test",
            origin="agent",
            status="in_progress",
            state={"action": "replacement"},
        )
        db.add(task)
        db.flush()
        put_fact(
            db,
            service,
            "product",
            "T2080",
            "model:test",
            kind="model_inference",
            status="inferred",
            confidence_bps=9900,
            confidence_method="model-self-report.test",
        )
        gate = assess_gate(
            db,
            service,
            risk="transactional",
            required_fields=["product"],
            verified_fields=["product"],
            task_id=task.id,
        )
        assert gate.decision == "handoff"
        assert "UNCONFIRMED_PRODUCT" in gate.reason_codes
    with pytest.raises(DBAPIError):
        with SessionLocal.begin() as db:
            db.execute(update(DecisionEvent).values(actor="tampered"))


def test_rule_package_requires_independent_reviewer_and_changes_decision(client):
    creator = TestClient(app)
    reviewer = TestClient(app)
    identify(creator, "seller")
    identify(reviewer, "seller")
    response = post(
        creator,
        "/api/staff/rule-packages",
        {
            "name": "after-sales-cn",
            "version": "2026.10.13",
            "products": ["T2080"],
            "rules": {
                "replenishment": {
                    "enabled": False,
                    "blocked_reason": "CONFIGURED_REPLENISHMENT_BLOCK",
                }
            },
        },
    )
    assert response.status_code == 200, response.text
    package = response.json()
    review_body = {
        "expected_version": 1,
        "decision": "approve",
        "note": "已复核规则范围、原因码和生效条件",
    }
    assert (
        post(
            creator,
            f"/api/staff/rule-packages/{package['id']}/review",
            review_body,
        ).status_code
        == 409
    )
    approved = post(
        reviewer,
        f"/api/staff/rule-packages/{package['id']}/review",
        review_body,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "published"

    service, _staff, _proof = authorized_service(client)
    task = next(item for item in service["tasks"] if item["kind"] == "after_sales")
    assert task["status"] == "rejected"
    assert task["resolution"] == "已保存核验结果，可联系工作人员复核"
    with SessionLocal() as db:
        assert (
            db.scalar(select(Task).where(Task.kind == "after_sales")).resolution
            == "CONFIGURED_REPLENISHMENT_BLOCK"
        )
        run = db.scalar(
            select(RuleRun).where(RuleRun.rule_package_id == package["id"])
        )
        assert run.policy_version == "after-sales-cn@2026.10.13"


def test_external_case_submit_and_verified_completion(client, monkeypatch):
    service, staff = ready_proposal(client)
    service = post(
        client,
        f"/api/services/{service['service_ref']}/confirm-case",
        confirm_body(client, service),
    ).json()
    service = act(staff, service, "takeover").json()
    case = service["cases"][0]
    service = post(
        staff,
        f"/api/services/{service['service_ref']}/case-review",
        {
            "expected_version": service["version"],
            "case_id": case["id"],
            "case_version": case["version"],
            "action": "claim",
            "note": "领取后核验材料并提交外部办理",
        },
    ).json()

    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.respond(
                {
                    "external_case_ref": "EXT-CASE-001",
                    "status": "accepted",
                }
            )

        def do_GET(self):  # noqa: N802
            self.respond(
                {
                    "external_case_ref": "EXT-CASE-001",
                    "status": "completed",
                    "provider_event_id": "provider-event-001",
                    "verified_at": "2026-10-13T12:00:00+00:00",
                }
            )

        def respond(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "case_api_base_url",
        f"http://127.0.0.1:{server.server_port}",
    )
    monkeypatch.setattr(settings, "case_api_token", "test-token")
    try:
        case = service["cases"][0]
        submitted = post(
            staff,
            f"/api/services/{service['service_ref']}/cases/{case['id']}/submit",
            {
                "expected_version": service["version"],
                "case_id": case["id"],
                "case_version": case["version"],
            },
        )
        assert submitted.status_code == 200, submitted.text
        service = submitted.json()
        assert service["cases"][0]["status"] == "accepted"
        assert service["cases"][0]["integration_mode"] == "external"
        case = service["cases"][0]
        completed = post(
            staff,
            f"/api/services/{service['service_ref']}/cases/{case['id']}/sync",
            {
                "expected_version": service["version"],
                "case_id": case["id"],
                "case_version": case["version"],
            },
        )
        assert completed.status_code == 200, completed.text
        service = completed.json()
        assert service["cases"][0]["status"] == "completed"
        assert service["automation_outcome"] == "case_submitted"
        assert requests[0]["address_ref"].startswith("command:")
        assert requests[0]["sn_suffix"] is None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_unhandled_graph_error_finishes_attempt_immediately(client, monkeypatch):
    identify(client)
    service = create(client, "T2080 清洁后故障")

    async def fail_graph(_runtime, _initial):
        raise ValueError("injected")

    monkeypatch.setattr("app.model.execute_graph", fail_graph)
    assert asyncio.run(run_one())
    current = client.get(f"/api/services/{service['service_ref']}").json()
    assert current["run"]["run_status"] == "failed"
    with SessionLocal() as db:
        attempt = db.scalar(select(RunAttempt))
        assert attempt.status == "failed"
        assert attempt.finished_at is not None
        assert attempt.error_code == "UNHANDLED_VALUEERROR"


def test_retry_resumes_from_safe_dispatch_checkpoint(client, monkeypatch):
    identify(client)
    service = create(client, "T2080 查询保修")
    with SessionLocal.begin() as db:
        job = db.scalar(select(Job))
        attempt = RunAttempt(
            id=uid(),
            run_id=job.id,
            version=job.run_version,
            status="failed",
            recovery={
                "resume_from": "dispatch",
                "safe_after": "understand",
                "input_version": db.scalar(select(Service)).evidence_version,
                "graph_version": "bounded-agents.v2",
            },
        )
        db.add(attempt)
        job.current_attempt_id = attempt.id
        job.state = "failed"
        current_service = db.scalar(select(Service))
        current_service.agent_state = {
            **current_service.agent_state,
            "understanding": {
                "intents": [{"intent": "policy", "action": "none", "confidence_bps": 9000}],
                "product_candidate": "T2080",
                "symptom": "查询保修",
                "order_ref": None,
                "country": None,
                "seller": None,
                "sn": None,
                "safety": False,
                "human_requested": False,
                "locale": "zh-CN",
                "observations": [],
                "field_confidences_bps": {"product": 9500},
            },
        }
    service = client.get(f"/api/services/{service['service_ref']}").json()
    retry = post(
        client,
        f"/api/services/{service['service_ref']}/retry-run",
        {
            "expected_version": service["version"],
            "run_id": service["run"]["run_id"],
            "expected_run_version": service["run"]["run_version"],
        },
    )
    assert retry.status_code == 200, retry.text
    captured = {}

    async def resumed_graph(runtime, initial):
        captured.update(initial)
        with SessionLocal.begin() as db:
            row = db.get(Service, initial["session_id"])
            row.agent_state = {
                **row.agent_state,
                "response": {
                    "content": "恢复完成",
                    "response_type": "text",
                    "locale": "zh-CN",
                    "next_action": "none",
                    "evidence_refs": [],
                    "claim_evidence_bindings": [],
                    "commitment_level": "informational",
                    "public_stage": "waiting_user",
                },
                "citations": [],
            }
        return {}

    monkeypatch.setattr("app.model.execute_graph", resumed_graph)
    assert asyncio.run(run_one())
    assert captured["resume_from"] == "dispatch"
    assert captured["understanding"]["intents"][0]["intent"] == "policy"


def test_external_order_adapter_retries_and_validates_schema(client, monkeypatch):
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):  # noqa: N802
            calls.append(self.path)
            if len(calls) == 1:
                self.send_response(503)
                self.end_headers()
                return
            payload = {
                "status": "found",
                "lines": [
                    {
                        "line_id": "external-line",
                        "sku": "T2080",
                        "product": "eufy S1 Pro",
                        "purchase_date": "2026-01-01",
                        "warranty_end_date": "2027-01-01",
                        "package_id": "external-package",
                        "tracking_status": "in transit",
                        "delivery_status": "not_delivered",
                        "dataset_sha256": "e" * 64,
                        "source_row": 1,
                    }
                ],
            }
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "order_integration_mode", "external")
    monkeypatch.setattr(
        settings,
        "order_api_base_url",
        f"http://127.0.0.1:{server.server_port}",
    )
    monkeypatch.setattr(settings, "order_api_token", "test-token")
    monkeypatch.setattr(settings, "tool_retry_base_seconds", 0)
    try:
        service, _staff, _proof = authorized_service(client, "T2080 查物流")
        assert service["tasks"][0]["status"] == "completed"
        assert len(calls) == 2
        with SessionLocal() as db:
            run = db.scalar(select(ToolRun).where(ToolRun.tool_id == "lookup_order"))
            assert run.attempts == 2
            assert run.output_payload["lines"][0]["line_id"] == "external-line"
        health = client.get("/api/health").json()
        assert health["capabilities"]["orders_mode"] == "external"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_sop_result_branch_and_precondition_are_executed(client):
    source()
    creator = TestClient(app)
    reviewer = TestClient(app)
    identify(creator, "seller")
    identify(reviewer, "seller")
    draft = post(
        creator,
        "/api/staff/sops",
        {
            "product": "T2080",
            "title": "两步滤网核验",
            "symptoms": ["滤网"],
            "source_ids": ["official-manual"],
            "steps": [
                {
                    "instruction": "先检查滤网是否已完全干燥。",
                    "expected_observation": "滤网表面无水分",
                    "stop_condition": "无法安全拆卸时停止",
                    "source_id": "official-manual",
                    "next_by_result": {"not_resolved": 1},
                },
                {
                    "instruction": "重新安装滤网并检查卡扣。",
                    "expected_observation": "滤网和卡扣均固定到位",
                    "stop_condition": "卡扣损坏时停止",
                    "source_id": "official-manual",
                    "preconditions": [
                        {"field": "product", "operator": "eq", "value": "T2080"}
                    ],
                },
            ],
        },
    ).json()
    approved = post(
        reviewer,
        f"/api/staff/sops/{draft['id']}/review",
        {
            "expected_version": draft["version"],
            "decision": "approve",
            "note": "已复核两步之间的前置条件和结果分支",
        },
    )
    assert approved.status_code == 200, approved.text
    identify(client)
    service = process(client, create(client, "T2080 滤网故障"))
    assert "完全干燥" in service["action_card"]["instruction"]
    card = service["action_card"]
    service = post(
        client,
        f"/api/services/{service['service_ref']}/step-feedback",
        {
            "expected_version": service["version"],
            "task_id": card["task_id"],
            "step_id": card["step_id"],
            "result": "not_resolved",
        },
    ).json()
    service = process(client, service)
    assert "重新安装" in service["action_card"]["instruction"]


def test_provider_retries_retryable_http_errors(monkeypatch):
    calls = 0

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            nonlocal calls
            calls += 1
            if calls == 1:
                self.send_response(503)
                self.end_headers()
                return
            content = json.dumps({"tool_id": "retrieve_knowledge"})
            body = json.dumps(
                {"choices": [{"message": {"content": content}}], "usage": {}}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Runtime:
        def consume(self, _kind):
            pass

        def guard(self):
            pass

        def provider_usage(self, _usage):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "test-token")
    monkeypatch.setattr(settings, "llm_model", "test-model")
    monkeypatch.setattr(
        settings,
        "llm_base_url",
        f"http://127.0.0.1:{server.server_port}/v1",
    )
    monkeypatch.setattr(settings, "llm_retry_base_seconds", 0)
    try:
        result = asyncio.run(
            structured(
                ExpertPlan,
                "Select a tool.",
                {"allowed_tool_ids": ["retrieve_knowledge"]},
                Runtime(),
            )
        )
        assert result.tool_id == "retrieve_knowledge"
        assert calls == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_understanding_profile_uses_fast_model_and_single_attempt(monkeypatch):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            length = int(self.headers["Content-Length"])
            requests.append(json.loads(self.rfile.read(length)))
            content = json.dumps({"tool_id": "retrieve_knowledge"})
            body = json.dumps(
                {"choices": [{"message": {"content": content}}], "usage": {}}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Runtime:
        def consume(self, _kind):
            pass

        def guard(self):
            pass

        def provider_usage(self, _usage):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "test-token")
    monkeypatch.setattr(settings, "llm_model", "slow-general-model")
    monkeypatch.setattr(settings, "llm_understand_model", "fast-understanding-model")
    monkeypatch.setattr(settings, "llm_understand_max_attempts", 1)
    monkeypatch.setattr(settings, "llm_understand_max_tokens", 900)
    monkeypatch.setattr(
        settings,
        "llm_base_url",
        f"http://127.0.0.1:{server.server_port}/v1",
    )
    try:
        result = asyncio.run(
            structured(
                ExpertPlan,
                "Select a tool.",
                {"allowed_tool_ids": ["retrieve_knowledge"]},
                Runtime(),
                profile="understanding",
            )
        )
        assert result.tool_id == "retrieve_knowledge"
        assert len(requests) == 1
        assert requests[0]["model"] == "fast-understanding-model"
        assert requests[0]["max_tokens"] == 900
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
