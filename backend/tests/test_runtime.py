"""Real HTTP and process boundary checks, using only the isolated test database."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from test_api import act, create, identify, post, source

from app.agent.graph import conversation_history
from app.agent.provider import ProviderError
from app.agent.runtime import checkpoint_snapshot, hydrate_graph_state
from app.agent.schemas import IntentCandidate, Understanding
from app.config import get_settings
from app.db import (
    Chunk,
    Document,
    Job,
    Message,
    QueryExample,
    QueryExampleProduct,
    Service,
    SessionLocal,
    Task,
    now,
)
from app.model import run_one
from app.query_support import retrieve_query_examples


def test_checkpoint_hydration_verifies_hash_and_identity():
    graph_state = {
        "session_id": "service-1",
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "source_message_id": "message-1",
        "understanding": {"intents": [{"intent": "usage"}]},
        "normalized_request": {"input_hash": "a" * 64},
        "delegation_refs": ["old-delegation"],
    }
    attempt = SimpleNamespace(
        checkpoint=checkpoint_snapshot(
            "understand",
            {"safe_after": "understand"},
            graph_state,
            3,
        )
    )
    service = SimpleNamespace(id="service-1", evidence_version=3)
    job = SimpleNamespace(id="run-1", message_id="message-1")
    restored = hydrate_graph_state(attempt, service, job)
    assert restored["understanding"] == graph_state["understanding"]
    assert restored["normalized_request"] == graph_state["normalized_request"]
    assert restored["resume_from"] == "dispatch"
    assert "attempt_id" not in restored
    assert "delegation_refs" not in restored

    attempt.checkpoint["graph_state"]["session_id"] = "tampered"
    assert hydrate_graph_state(attempt, service, job) is None


@pytest.mark.parametrize("mode", ["answer", "bad_citation", "handoff", "lease_reclaimed"])
def test_model_http_protocol_and_late_response_guards(client, monkeypatch, mode):
    source()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "local-protocol-test")
    monkeypatch.setattr(settings, "llm_model", "local-protocol-test")
    monkeypatch.setattr(settings, "llm_understand_model", "local-protocol-test")
    received = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            assert self.path == "/v1/chat/completions"
            if mode == "handoff":
                latest = client.get(f"/api/services/{service['service_ref']}").json()
                assert act(client, latest, "handoff").status_code == 200
            if mode == "lease_reclaimed":
                with SessionLocal.begin() as db:
                    db.scalar(select(Job)).lease_until = now() + timedelta(seconds=240)
            prompt = received[-1]["messages"][0]["content"]
            if '"intents"' in prompt:
                answer = {"intents": [{"intent": "usage"}], "symptom": "清洁滤网"}
            elif '"tool_id"' in prompt:
                answer = {"tool_id": "retrieve_knowledge"}
            else:
                answer = {
                    "source_ids": ["invented" if mode == "bad_citation" else "official-manual:1"],
                }
            body = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(settings, "llm_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    try:
        identify(client)
        service = create(client, "T2080 清洁滤网以后怎么处理？")
        assert asyncio.run(run_one())
        actual = client.get(f"/api/services/{service['service_ref']}").json()
        assert received[0]["model"] == "local-protocol-test"
        assert "T2080 清洁滤网以后怎么处理？" in received[0]["messages"][-1]["content"]
        if mode == "answer":
            assert len(received) == 3
            assert actual["messages"][-1]["role"] == "ai"
            assert actual["messages"][-1]["citations"][0]["id"] == "official-manual:1"
        elif mode == "bad_citation":
            assert actual["messages"][-1]["role"] == "system"
            assert actual["messages"][-1]["citations"] == []
        else:
            assert len(actual["messages"]) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize(
    "acceptance,expected_ai",
    [
        (
            {
                "matches": True,
                "confidence_bps": 8000,
                "answer": "请等待滤网完全干燥，再重新安装滤网。",
            },
            True,
        ),
        ({"matches": False, "confidence_bps": 2000, "answer": "资料与问题不符。"}, False),
        (None, True),
    ],
)
def test_troubleshoot_qa_acceptance_decides_handoff(
    client, monkeypatch, acceptance, expected_ai
):
    # 知识源带 product_numbers，否则会被 T2080 产品过滤排除（与 source() 夹具不同）。
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="official-manual",
                title="官方测试说明书片段",
                url="https://service.eufy.com/",
                kind="manual",
                sha256="a" * 64,
                product_numbers=["T2080"],
            )
        )
        db.flush()
        db.add(
            Chunk(
                id="official-manual:1",
                document_id="official-manual",
                page=1,
                content="清洁滤网后，应等待滤网完全干燥，再重新安装滤网。",
            )
        )
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "local-protocol-test")
    monkeypatch.setattr(settings, "llm_model", "local-protocol-test")
    monkeypatch.setattr(settings, "llm_understand_model", "local-protocol-test")

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):  # noqa: N802
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = payload["messages"][0]["content"]
            if '"intents"' in prompt:
                answer = {"intents": [{"intent": "troubleshoot"}], "symptom": "滤网清洁"}
            elif '"tool_id"' in prompt:
                answer = {"tool_id": "retrieve_knowledge"}
            elif '"source_ids"' in prompt:
                answer = {"source_ids": ["official-manual:1"]}
            else:
                answer = acceptance
            body = json.dumps(
                {"choices": [{"message": {"content": json.dumps(answer, ensure_ascii=False)}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings, "llm_base_url", f"http://127.0.0.1:{server.server_port}/v1"
    )
    try:
        identify(client)
        service = create(client, "T2080 滤网清洁后怎么处理？")
        assert asyncio.run(run_one())
        actual = client.get(f"/api/services/{service['service_ref']}").json()
        assert actual["messages"][-1]["role"] == ("ai" if expected_ai else "buyer")
        if expected_ai:
            assert "滤网完全干燥" in actual["messages"][-1]["content"]
            assert actual["messages"][-1]["citations"][0]["id"] == "official-manual:1"
            assert actual["handoff"] is False
            with SessionLocal() as db:
                diagnostic = db.scalar(
                    select(Task).where(Task.kind == "troubleshoot")
                )
                assert diagnostic.status == "completed"
                assert diagnostic.state["qa_answered"] is True
                assert diagnostic.state["qa_answer_mode"] == (
                    "extractive_provider_fallback" if acceptance is None else "model"
                )
        else:
            assert actual["handoff"] is True
            assert actual["handoff_status"] == "queued"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_understanding_receives_bounded_multiturn_history(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "history-test")
    monkeypatch.setattr(settings, "llm_model", "history-test")
    received = []

    async def fake_structured(
        schema,
        _instruction,
        data,
        _runtime,
        images=(),
        videos=(),
        **_kwargs,
    ):
        assert schema is Understanding
        assert not images
        assert not videos
        received.append(data)
        return Understanding(
            intents=[IntentCandidate(intent="unknown")],
            dialogue_act="follow_up",
            symptom=data["message"],
        )

    monkeypatch.setattr("app.agent.graph.structured", fake_structured)
    identify(client)
    service = create(client, "你好")
    assert asyncio.run(run_one())
    service = client.get(f"/api/services/{service['service_ref']}").json()
    assert "你好，我是小序" in service["messages"][-1]["content"]

    sent = post(
        client,
        f"/api/services/{service['service_ref']}/messages",
        {
            "content": "还是刚才那个情况",
            "expected_version": service["version"],
            "use_images": False,
        },
    )
    assert sent.status_code == 200, sent.text
    assert asyncio.run(run_one())

    assert len(received) == 1
    assert received[0]["message"] == "还是刚才那个情况"
    assert received[0]["conversation_history"][0] == {
        "role": "user",
        "source_role": "buyer",
        "content": "你好",
    }
    assert received[0]["conversation_history"][1]["role"] == "assistant"
    assert received[0]["conversation_history"][1]["source_role"] == "ai"
    assert "你好，我是小序" in received[0]["conversation_history"][1]["content"]
    assert all(
        item["content"] != "还是刚才那个情况" for item in received[0]["conversation_history"]
    )


def test_query_support_reaches_model_and_degrades_when_provider_fails(
    client,
    monkeypatch,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_api_key", "query-support-test")
    monkeypatch.setattr(settings, "llm_model", "query-support-test")
    with SessionLocal.begin() as db:
        db.add(
            Document(
                id="knowledge-query-support",
                title="How do I configure room cleaning?",
                url="competition://fixture/query-support",
                kind="competition_qa",
                language="en",
                sha256="a" * 64,
                product_numbers=["T2080"],
                visibility="public",
                source_row=2,
                dataset_sha256="a" * 64,
            )
        )
        db.flush()
        db.add(
            QueryExample(
                id="query-example-support",
                source_knowledge_id="knowledge-query-support",
                query_text="How do I configure room cleaning?",
                domain="clean",
                route_hint="usage",
                hint_method="rule_v1",
                hint_version="query-route-test.v1",
                visibility="public",
                source_sha256="a" * 64,
                dataset_sha256="a" * 64,
                query_index_version="query-examples.test.v1",
                usage_scope="understanding_support",
                active=True,
                source_row=2,
            )
        )
        db.flush()
        db.add(
            QueryExampleProduct(
                query_example_id="query-example-support",
                product_number="T2080",
            )
        )
    with SessionLocal() as db:
        seeded_support = retrieve_query_examples(
            db,
            "T2080 configure room cleaning",
            product_number="T2080",
        )
    assert seeded_support["found"] is True
    assert [item["query_example_id"] for item in seeded_support["examples"]] == [
        "query-example-support"
    ]
    received = []

    async def failing_structured(
        schema,
        _instruction,
        data,
        _runtime,
        images=(),
        videos=(),
        **_kwargs,
    ):
        assert schema is Understanding
        assert not images
        assert not videos
        received.append(data)
        raise ProviderError("fixture provider unavailable")

    monkeypatch.setattr("app.agent.graph.structured", failing_structured)
    identify(client)
    service = create(client, "T2080 configure room cleaning")
    assert asyncio.run(run_one())

    assert len(received) == 1
    support = received[0]["understanding_support"]
    assert [item["query_example_id"] for item in support] == ["query-example-support"]
    assert support[0]["product_numbers"] == ["T2080"]
    assert support[0]["route_hint"] == "usage"
    assert "action" not in support[0]
    assert "answer" not in support[0]
    with SessionLocal() as db:
        stored = db.scalar(select(Service).where(Service.service_ref == service["service_ref"]))
        intents = stored.agent_state["normalized_request"]["intents"]
    assert [(item["intent"], item["action"]) for item in intents] == [("usage", "none")]
    assert all(item["request_item_id"] for item in intents)


def test_conversation_history_budget_prefers_most_recent_messages():
    with SessionLocal.begin() as db:
        service = Service(owner="history-owner", title="history")
        db.add(service)
        db.flush()
        for index in range(15):
            db.add(
                Message(
                    session_id=service.id,
                    role="buyer" if index % 2 == 0 else "ai",
                    content=f"{index:02d}-" + ("x" * 700),
                )
            )
        source = Message(session_id=service.id, role="buyer", content="current")
        db.add(source)
        db.flush()
        db.add(Message(session_id=service.id, role="buyer", content="future"))
        db.flush()
        history = conversation_history(
            db,
            service,
            source.id,
            limit=12,
            max_chars=1800,
        )

    # 更早的消息（00-13）被窗口挤出后以确定性摘要保留在头部。
    assert history[0]["source_role"] == "summary"
    assert "00-" in history[0]["content"]
    assert "02-" in history[0]["content"]
    assert "13-" in history[0]["content"], "预算截断挤出窗口的消息也进摘要"
    assert history[1]["content"].startswith("14-")
    assert history[-1]["content"].startswith("14-")
    assert history[-1]["role"] == "user"
    assert sum(len(item["content"]) for item in history) <= 1800
    assert all(item["content"] != "current" for item in history)
    assert all(item["content"] != "future" for item in history)


def test_conversation_history_summary_keeps_head_and_drops_with_small_budget():
    with SessionLocal.begin() as db:
        service = Service(owner="history-owner-2", title="history")
        db.add(service)
        db.flush()
        for index in range(30):
            db.add(
                Message(
                    session_id=service.id,
                    role="buyer",
                    content=f"msg-{index:02d}-" + ("y" * 300),
                )
            )
        source = Message(session_id=service.id, role="buyer", content="current")
        db.add(source)
        db.flush()
        history = conversation_history(db, service, source.id, limit=12, max_chars=6000)

    # 摘要只覆盖窗口外最近的 tail_limit 条，且会话头部（00 消息）优先保留。
    assert history[0]["source_role"] == "summary"
    assert "msg-00" in history[0]["content"]
    assert "msg-05" in history[0]["content"]  # 窗口外第 6 条仍在 tail_limit 覆盖内
    assert "msg-17" not in history[0]["content"]  # 窗口内消息不进摘要
    assert len(history[0]["content"]) <= 1200
    # 摘要 + 原文窗口总预算受控。
    assert sum(len(item["content"]) for item in history) <= 6000


@contextmanager
def backend_process(tmp_path):
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
    environment = {
        **os.environ,
        "UPLOAD_DIR": get_settings().upload_dir,
        "LLM_API_KEY": "",
        "LLM_MODEL": "",
    }
    with (tmp_path / "server.log").open("a") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=Path(__file__).parents[1],
            env=environment,
            stdout=log,
            stderr=log,
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5) as http:
                deadline = time.monotonic() + 10
                while True:
                    assert process.poll() is None
                    try:
                        if http.get("/api/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    assert time.monotonic() < deadline, "Backend did not start"
                    time.sleep(0.05)
                yield http
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_process_restart_restores_identity_service_messages_and_sse_cursor(client, tmp_path):
    identify(client)
    service = create(client)
    asyncio.run(run_one())
    service = client.get(f"/api/services/{service['service_ref']}").json()
    ref = service["service_ref"]
    cursor = max(e["id"] for e in service["events"])
    for _restart in range(2):
        with backend_process(tmp_path) as http:
            http.cookies.update(dict(client.cookies.items()))
            assert http.get("/api/services").json()[0]["service_ref"] == ref
            snapshot = http.get(f"/api/services/{ref}").json()
            assert snapshot["messages"] == service["messages"]
            response = post(
                client,
                f"/api/services/{ref}/messages",
                {"content": "重启后补充情况", "expected_version": snapshot["version"]},
            )
            assert response.status_code == 200
            service = response.json()
            asyncio.run(run_one())
            service = client.get(f"/api/services/{ref}").json()
            with http.stream(
                "GET",
                f"/api/services/{ref}/events",
                headers={"Last-Event-ID": str(cursor)},
            ) as events:
                assert events.status_code == 200
                for line in events.iter_lines():
                    if line.startswith("id: "):
                        next_cursor = int(line[4:])
                        assert next_cursor > cursor
                        cursor = next_cursor
                        break
                else:
                    pytest.fail("No persisted event replayed")


def test_background_graph_and_rapid_messages_keep_http_responsive(client, tmp_path):
    identify(client)
    with backend_process(tmp_path) as http:
        http.cookies.update(dict(client.cookies.items()))
        http.headers["X-CSRF-Token"] = client.headers["X-CSRF-Token"]
        for index in range(8):
            response = post(
                http,
                "/api/services",
                {
                    "content": "T8D04 无法重新连接",
                    "product_id": "a08J1000000Y0BHIA0",
                },
            )
            assert response.status_code == 201
            service = response.json()
            response = post(
                http,
                f"/api/services/{service['service_ref']}/messages",
                {
                    "content": f"已尝试重新连接 {index}",
                    "expected_version": service["version"],
                },
            )
            # A stage-version race is a bounded conflict, never a stalled request.
            assert response.status_code in {200, 409}
            assert http.get("/api/health").status_code == 200
