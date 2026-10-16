"""Non-evidence image generation is isolated from service evidence and decisions."""

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image
from sqlalchemy import func, select
from test_api import identify

from app.config import get_settings
from app.db import Attachment, DecisionEvent, Evidence, GateDecision, SessionLocal


def png_fixture() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), "#225588").save(output, format="PNG")
    return output.getvalue()


def table_counts() -> tuple[int, int, int, int]:
    with SessionLocal() as db:
        return tuple(
            db.scalar(select(func.count()).select_from(model)) or 0
            for model in (Attachment, Evidence, GateDecision, DecisionEvent)
        )


def test_content_image_is_staff_only_and_physically_non_evidence(client, tmp_path, monkeypatch):
    requests: list[dict] = []
    image = png_fixture()

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            payload = {
                "created": 123,
                "model": "seedream-provider-model",
                "data": [{"b64_json": base64.b64encode(image).decode()}],
                "usage": {"total_tokens": 12},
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
    monkeypatch.setattr(settings, "image_generation_enabled", True)
    monkeypatch.setattr(
        settings,
        "image_generation_api_url",
        f"http://127.0.0.1:{server.server_port}/v1/images/generations",
    )
    monkeypatch.setattr(settings, "image_generation_api_key", "image-test-key")
    monkeypatch.setattr(settings, "generated_content_dir", str(tmp_path / "generated-content"))
    before = table_counts()
    try:
        identify(client, "seller")
        response = client.post(
            "/api/v1/content-images/generations",
            json={
                "prompt": "绘制一张帮助文档中的滤网清洁示意图",
                "purpose": "help_document",
                "size": "1K",
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["classification"] == "non_evidence"
        assert result["evidence_eligible"] is False
        assert result["decision_eligible"] is False
        fetched = client.get(result["url"])
        assert fetched.status_code == 200
        assert fetched.content == image
        assert fetched.headers["x-traceweave-content-class"] == "non-evidence"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert table_counts() == before
    assert requests[0]["model"] == "hackathon/v_model/doubao-seedream-5-0-pro"
    assert requests[0]["response_format"] == "b64_json"
