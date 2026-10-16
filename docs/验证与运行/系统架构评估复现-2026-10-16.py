"""Reproduce architecture counterexamples in a newly created, isolated PostgreSQL DB.

Run from the repository with backend/.venv/bin/python. No application DB is used.
External business acceptance is an HTTP protocol simulation, not a live provider.
The dedicated database remains available for inspection.
"""
# pyright: reportMissingImports=false, reportUnusedImport=false

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    database = f"traceweave_architecture_repro_{uuid4().hex[:12]}_test"
    subprocess.run(["createdb", database], check=True, capture_output=True)
    os.chdir(ROOT / "backend")
    sys.path[:0] = [str(ROOT / "backend/tests"), str(ROOT / "backend")]
    database_url = f"postgresql+psycopg:///{database}"
    if not database.endswith("_test"):
        raise RuntimeError("Reproduction database name must end in _test")
    os.environ.update(
        DATABASE_URL=database_url,
        TEST_DATABASE_URL=database_url,
        APP_ENV="test",
        WORKER_ENABLED="false",
        LLM_API_KEY="",
        LLM_MODEL="",
        CASE_API_BASE_URL="",
        CASE_API_TOKEN="",
        ASR_ENABLED="false",
        TTS_ENABLED="false",
    )

    import app.agent.tools as case_tools
    from alembic import command
    from alembic.config import Config
    from app.agent.emotion import assess_emotion
    from app.agent.graph import normalize_request
    from app.agent.schemas import IntentCandidate, Understanding
    from app.config import get_settings
    from app.db import (
        Base,
        Chunk,
        Document,
        ServiceCase,
        SessionLocal,
        Task,
        ToolRun,
        engine,
    )
    from app.knowledge import retrieve_with_diagnostics
    from app.main import app
    from fastapi.testclient import TestClient
    from sqlalchemy import select, text
    from test_agent import (
        authorized_service,
        confirm_body,
        material,
        process,
        ready_proposal,
    )
    from test_api import act, create, identify, post, source

    command.upgrade(Config(str(ROOT / "backend/alembic.ini")), "head")
    settings = get_settings()
    result = {"schema_version": "1.0", "scope": "isolated_contract_fixtures",
              "database": database, "checks": {}}
    checks = result["checks"]
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)

    def clean():
        with engine.begin() as connection:
            connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        settings.upload_dir = tempfile.mkdtemp(prefix="anker-architecture-repro-")
        settings.case_api_base_url = ""
        settings.case_integration_mode = "assisted"

    def new_client():
        client = TestClient(app)
        identify(client)
        return client

    clean()
    client = new_client()
    service, _ = ready_proposal(client)
    service = post(client, f"/api/v1/services/{service['service_ref']}/confirm-case",
                   confirm_body(client, service)).json()
    response = post(client, f"/api/v1/services/{service['service_ref']}/satisfaction",
                    {"expected_version": service["version"], "score": 5, "nps_score": "promoter"})
    with SessionLocal() as db:
        checks["I01"] = {"http_status": response.status_code,
                         "conversation_status": response.json().get("conversation_status"),
                         "case_status": db.scalar(select(ServiceCase)).status,
                         "task_statuses": [t.status for t in db.scalars(select(Task))]}

    clean()
    settings.case_integration_mode = "sandbox"
    client = new_client()
    service, _, proof = authorized_service(client, "T2080 我想退款")
    for field, data in [("address", "上海市 ***"), ("fault_evidence", proof), ("sn", "fixture-sn")]:
        service = process(client, material(client, service, field, data, redacted=field == "address"))
    response = post(client, f"/api/v1/services/{service['service_ref']}/confirm-case",
                    confirm_body(client, service))
    case = response.json()["cases"][0]
    checks["I02"] = {"http_status": response.status_code, "action": case["action_type"],
                     "mode": case["integration_mode"], "case_status": case["status"]}

    clean()
    settings.case_api_base_url = "http://127.0.0.1:9"
    client = new_client()
    service, staff = ready_proposal(client)
    service = post(client, f"/api/v1/services/{service['service_ref']}/confirm-case",
                   confirm_body(client, service)).json()
    case = service["cases"][0]
    service = post(staff, f"/api/v1/services/{service['service_ref']}/case-review",
                   {"expected_version": service["version"], "case_id": case["id"],
                    "case_version": case["version"], "action": "claim", "note": "隔离架构复现外部新单"}).json()
    case = service["cases"][0]
    response = post(staff, f"/api/v1/services/{service['service_ref']}/cases/{case['id']}/submit",
                    {"expected_version": service["version"], "case_id": case["id"],
                     "case_version": case["version"]})
    checks["I03"] = {"mode": case["integration_mode"], "case_status": case["status"],
                     "submit_http_status": response.status_code, "code": response.json().get("code")}

    clean()
    client = new_client()
    service, staff = ready_proposal(client)
    service = post(client, f"/api/v1/services/{service['service_ref']}/confirm-case",
                   confirm_body(client, service)).json()
    service = act(staff, service, "takeover").json()
    rows = staff.get("/api/v1/staff/services").json()
    row = next(r for r in rows if r["service_ref"] == service["service_ref"])
    checks["I07"] = {"handoff_status": row["handoff_status"],
                     "owned_filter_matches": row["handoff_status"] == "active",
                     "ownership_fields": [k for k in row if "assign" in k or "owned" in k]}
    case = service["cases"][0]
    service = post(staff, f"/api/v1/services/{service['service_ref']}/case-review",
                   {"expected_version": service["version"], "case_id": case["id"],
                    "case_version": case["version"], "action": "claim", "note": "隔离架构复现命令顺序"}).json()
    case = service["cases"][0]
    calls = []

    def protocol_response(request):
        calls.append({"path": request.url.path,
                      "has_upstream_idempotency_key": bool(request.headers.get("Idempotency-Key"))})
        return case_tools.httpx.Response(200, json={
            "external_case_ref": "REPRO-EXTERNAL-ONLY", "status": "accepted",
        })

    original_client = case_tools.httpx.AsyncClient
    case_tools.httpx.AsyncClient = lambda **kwargs: original_client(
        **kwargs, trust_env=False, transport=case_tools.httpx.MockTransport(protocol_response)
    )
    settings.case_api_base_url = "https://protocol.example.test"
    try:
        response = staff.post(
            f"/api/v1/services/{service['service_ref']}/cases/{case['id']}/submit",
            json={"expected_version": service["version"], "case_id": case["id"],
                  "case_version": case["version"]},
        )
        with SessionLocal() as db:
            checks["I04"] = {
                "provider_scope": "isolated_http_protocol_mock",
                "http_status": response.status_code, "code": response.json().get("code"),
                "upstream_calls": calls, "local_case_status": db.get(ServiceCase, case["id"]).status,
                "tool_status": db.scalar(select(ToolRun).where(ToolRun.tool_id == "submit_case")).status,
            }
    finally:
        case_tools.httpx.AsyncClient = original_client
        settings.case_api_base_url = ""

    clean()
    source()
    client = new_client()
    service = create(client, "清洁滤网")
    response = client.get(f"/api/v1/services/{service['service_ref']}")
    citations = [c for m in response.json()["messages"] for c in m["citations"]]
    checks["I05"] = {"http_status": response.status_code, "citation_count": len(citations),
                     "citation_fields": sorted(citations[0]) if citations else []}
    with SessionLocal.begin() as db:
        db.add(Document(id="repro-private", title="PRIVATE-REPRO-ONLY", kind="manual",
                        url="https://example.test/private", visibility="private", sha256="b" * 64))
    response = TestClient(app).get("/api/v1/resources")
    checks["I06"] = {"http_status": response.status_code,
                     "private_metadata_returned": any(d["id"] == "repro-private"
                                                      for d in response.json()["documents"])}

    parsed = Understanding(intents=[
        IntentCandidate(intent="usage", request_item_id="usage-line-1", key_fields={"line_id": "line-1"}),
        IntentCandidate(intent="usage", request_item_id="usage-line-2", key_fields={"line_id": "line-2"}),
    ])
    normalized = normalize_request(parsed, source_message_id="repro-message",
                                   content="两项独立使用诉求", known={"product": "T2080"})
    checks["I08"] = {"input_items": 2, "normalized_items": len(normalized.intents),
                     "remaining_request_item_ids": [i.request_item_id for i in normalized.intents]}

    clean()
    with SessionLocal.begin() as db:
        for i in range(7):
            db.add(Document(id=f"metric-{i}", title="Metric contract fixture", kind="article",
                            url="https://example.test/fixture", sha256="a" * 64))
        db.flush()
        for i in range(7):
            db.add(Chunk(id=f"metric-{i}:1", document_id=f"metric-{i}", page=1, content="clean filter"))
    with SessionLocal() as db:
        all_rows = retrieve_with_diagnostics(db, "clean filter", limit=100)
        limited = retrieve_with_diagnostics(db, "clean filter", limit=5)
    checks["I12"] = {"supported_without_limit": len(all_rows["sources"]),
                     "returned_top5": len(limited["sources"]),
                     "reported_rejected_unsupported": limited["rejected_unsupported"]}
    checks["I17"] = {
        content: assess_emotion(content).level for content in (
            "我没有投诉，只是想知道怎么清洁滤网", "我不生气，不用投诉",
        )
    }
    result["script_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    output.chmod(0o600)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
