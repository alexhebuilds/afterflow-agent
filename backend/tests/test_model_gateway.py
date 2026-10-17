"""Role routing, protocol adaptation and direct-video opt-in tests."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agent.provider import _validate_structured_content, candidate_text, structured
from app.config import Settings, get_settings
from app.db import CaseOperation, Evidence, GateDecision, SessionLocal, Task
from app.model_registry import MODELS, model_for_role


class Answer(BaseModel):
    summary: str


def test_structured_boundary_accepts_json_code_fence_but_keeps_schema_validation():
    parsed = _validate_structured_content(
        Answer,
        '```json\n{"summary":"purchase proof"}\n```',
    )
    assert parsed.summary == "purchase proof"


def test_registry_has_nine_gateway_models_and_legacy_role_fallback():
    assert len(MODELS) == 9
    settings = Settings(
        _env_file=None,
        llm_model="legacy-compatible-model",
        llm_vision=True,
    )
    primary, primary_protocol = model_for_role(settings, "primary")
    review, review_protocol = model_for_role(settings, "review")
    assert primary.model_id == review.model_id == "legacy-compatible-model"
    assert primary_protocol == review_protocol == "openai"
    assert primary.capabilities == frozenset({"text", "vision"})


def test_openai_and_anthropic_calls_are_observable(monkeypatch):
    requests: list[dict] = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(
                {
                    "path": self.path,
                    "body": body,
                    "anthropic_version": self.headers.get("anthropic-version"),
                }
            )
            if self.path == "/messages":
                payload = {
                    "content": [{"type": "text", "text": "候选复核意见"}],
                    "usage": {"input_tokens": 8, "output_tokens": 4},
                }
            else:
                payload = {
                    "choices": [{"message": {"content": "候选分类"}}],
                    "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
                }
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(settings, "llm_api_key", "gateway-test-key")
    with SessionLocal() as db:
        before = tuple(
            db.scalar(select(func.count()).select_from(model)) or 0
            for model in (Evidence, GateDecision, Task, CaseOperation)
        )
    try:
        openai = asyncio.run(
            candidate_text(
                "Classify the request.",
                "机器不充电",
                role="classify",
                explicit_model="hackathon/v_model/deepseek-v4.1-flash",
            )
        )
        anthropic = asyncio.run(
            candidate_text(
                "Review the candidate.",
                "候选答案",
                role="review",
                explicit_model="hackathon/v_model/glm-5.2",
                protocol="anthropic",
            )
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert openai.candidate_only is True
    assert openai.usage["total_tokens"] == 8
    assert openai.latency_ms >= 0
    assert anthropic.candidate_only is True
    assert anthropic.usage == {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12}
    assert requests[0]["path"] == "/chat/completions"
    assert requests[0]["body"]["model"] == "hackathon/v_model/deepseek-v4.1-flash"
    assert requests[1]["path"] == "/messages"
    assert requests[1]["anthropic_version"] == "2023-06-01"
    assert requests[1]["body"]["model"] == "hackathon/v_model/anthropic-glm-5.2"
    with SessionLocal() as db:
        after = tuple(
            db.scalar(select(func.count()).select_from(model)) or 0
            for model in (Evidence, GateDecision, Task, CaseOperation)
        )
    assert after == before


def test_direct_video_uses_nova_role_without_removing_frame_baseline(tmp_path, monkeypatch):
    requests: list[dict] = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            payload = {
                "choices": [{"message": {"content": '{"summary":"direct video candidate"}'}}],
                "usage": {},
            }
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            pass

    class Runtime:
        def __init__(self):
            self.usage = []

        def consume(self, _kind):
            pass

        def guard(self):
            pass

        def provider_usage(self, usage):
            self.usage.append(usage)

    video = tmp_path / "same-source.mp4"
    video.write_bytes(b"bounded-video-fixture")
    item = SimpleNamespace(id="video-1", path=str(video), mime="video/mp4")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(settings, "llm_api_key", "gateway-test-key")
    monkeypatch.setattr(settings, "llm_video_model", "hackathon/v_model/nova-pro")
    runtime = Runtime()
    try:
        result = asyncio.run(
            structured(Answer, "Summarize observations.", {}, runtime, videos=[item])
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert result.summary == "direct video candidate"
    assert requests[0]["model"] == "hackathon/v_model/nova-pro"
    content = requests[0]["messages"][1]["content"]
    assert content[1]["image_url"]["url"].startswith("data:video/mp4;base64,")
    assert runtime.usage[0]["_traceweave"]["role"] == "video"
    assert runtime.usage[0]["_traceweave"]["model"] == "hackathon/v_model/nova-pro"
