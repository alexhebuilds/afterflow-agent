import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy import select

from app.config import get_settings
from app.db import Message, Service, SessionLocal


def identify(client):
    identity = client.get("/api/auth/me").json()
    client.headers["X-CSRF-Token"] = identity["csrf"]
    return identity


def create_service(client, content="需要语音说明"):
    response = client.post(
        "/api/services",
        json={"content": content},
        headers={"Idempotency-Key": "speech-create-service"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_public_reply(service_ref: str, content: str) -> str:
    with SessionLocal.begin() as db:
        service = db.scalar(select(Service).where(Service.service_ref == service_ref))
        message = Message(session_id=service.id, role="ai", content=content)
        db.add(message)
        db.flush()
        return message.id


def wav_fixture() -> bytes:
    samples = b"\x00\x00" * 16
    return (
        b"RIFF"
        + (36 + len(samples)).to_bytes(4, "little")
        + b"WAVEfmt "
        + (16).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (1).to_bytes(2, "little")
        + (24000).to_bytes(4, "little")
        + (48000).to_bytes(4, "little")
        + (2).to_bytes(2, "little")
        + (16).to_bytes(2, "little")
        + b"data"
        + len(samples).to_bytes(4, "little")
        + samples
    )


def test_tts_render_is_authenticated_cached_and_fails_closed(client, tmp_path, monkeypatch):
    requests: list[dict] = []
    audio = wav_fixture()

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(size))
            requests.append(
                {
                    "body": body,
                    "provider": self.headers["x-model-provider"],
                    "authorization": self.headers["Authorization"],
                }
            )
            if body["input"]["text"] == "供应方失败":
                self.send_response(400)
                self.end_headers()
                return
            payload = {
                "output": {
                    "audio": {
                        "data": base64.b64encode(audio).decode(),
                        "url": "",
                    }
                }
            }
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = get_settings()
    monkeypatch.setattr(settings, "tts_enabled", True)
    monkeypatch.setattr(settings, "tts_api_url", f"http://127.0.0.1:{server.server_port}/tts")
    monkeypatch.setattr(settings, "tts_api_key", "speech-test-key")
    monkeypatch.setattr(settings, "tts_cache_dir", str(tmp_path / "speech"))

    try:
        identify(client)
        service = create_service(client)
        message_id = add_public_reply(service["service_ref"], "请先断开设备电源。")
        health = client.get("/api/v1/health").json()["capabilities"]
        assert health["speech"] is True
        assert health["speech_mode"] == "api"

        first = client.post(f"/api/v1/messages/{message_id}/speech-renders")
        assert first.status_code == 200, first.text
        assert first.json()["source"] == "api_tts"
        assert first.json()["cached"] is False
        assert len(requests) == 1
        assert requests[0]["provider"] == settings.tts_provider
        assert requests[0]["authorization"] == "Bearer speech-test-key"
        assert requests[0]["body"]["input"]["text"] == "请先断开设备电源。"

        second = client.post(f"/api/v1/messages/{message_id}/speech-renders")
        assert second.status_code == 200
        assert second.json()["cached"] is True
        assert len(requests) == 1

        media = client.get(first.json()["url"])
        assert media.status_code == 200
        assert media.headers["content-type"] == "audio/wav"
        assert media.content == audio

        outsider = type(client)(client.app)
        identify(outsider)
        assert outsider.get(first.json()["url"]).status_code == 404

        buyer_message = service["messages"][0]["id"]
        forbidden = client.post(f"/api/v1/messages/{buyer_message}/speech-renders")
        assert forbidden.status_code == 409
        assert forbidden.json()["code"] == "SPEECH_SOURCE_NOT_ALLOWED"

        failed_id = add_public_reply(service["service_ref"], "供应方失败")
        failed = client.post(f"/api/v1/messages/{failed_id}/speech-renders")
        assert failed.status_code == 503
        assert failed.json()["code"] == "SPEECH_PROVIDER_UNAVAILABLE"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
