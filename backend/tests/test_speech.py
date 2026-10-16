import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import select
from test_api import identify

from app.config import Settings, get_settings
from app.db import Message, Service, SessionLocal
from app.speech import (
    SpeechError,
    _download_audio,
    _provider_audio,
    _provider_payload,
    speech_segments,
)
from app.voice_enrollment import EnrollmentError, enroll_voice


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


def test_emotion_style_changes_prosody_without_overriding_provider_configuration(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "tts_rate", 1.0)
    monkeypatch.setattr(settings, "tts_pitch", 1.0)
    monkeypatch.setattr(settings, "tts_volume", 1.0)
    monkeypatch.setattr(settings, "tts_instruction", "自然")

    standard = _provider_payload("您好", settings)["input"]
    comfort = _provider_payload("您好", settings, "comfort_first")["input"]
    escalation = _provider_payload("您好", settings, "escalation_alert")["input"]

    assert standard["rate"] == standard["pitch"] == 1.0
    assert comfort["rate"] == 0.92
    assert comfort["pitch"] == 0.96
    assert "共情" in comfort["instruction"]
    assert escalation["rate"] == 0.9
    assert "平静" in escalation["instruction"]


def test_dashscope_websocket_tts_uses_direct_key_voice_and_wav(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "tts_provider", "dashscope_ws")
    monkeypatch.setattr(settings, "tts_api_key", "direct-tts-test-key")
    monkeypatch.setattr(settings, "tts_api_url", "wss://example.invalid/api-ws/v1/inference")
    monkeypatch.setattr(settings, "tts_model", "qwen-audio-3.0-tts-flash")
    monkeypatch.setattr(settings, "tts_voice", "longanhuan_v3.6")
    observed = {}

    class FakeSynthesizer:
        def __init__(self, **kwargs):
            observed.update(kwargs)

        def call(self, text, timeout_millis):
            observed["text"] = text
            observed["timeout_millis"] = timeout_millis
            return wav_fixture()

    monkeypatch.setattr("app.speech.SpeechSynthesizer", FakeSynthesizer)
    assert _provider_audio("请先检查设备电源。", settings, "comfort_first") == wav_fixture()
    assert observed["model"] == "qwen-audio-3.0-tts-flash"
    assert observed["voice"] == "longanhuan_v3.6"
    assert observed["url"] == "wss://example.invalid/api-ws/v1/inference"
    assert observed["speech_rate"] == round(settings.tts_rate * 0.92, 3)
    assert "共情" in observed["instruction"]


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
                    "provider": self.headers.get("x-model-provider"),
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
    monkeypatch.setattr(settings, "tts_provider", "dashscope_audio")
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
        assert first.json()["text"] == "请先断开设备电源。"
        assert first.json()["segment_index"] == 0
        assert first.json()["segment_count"] == 1
        assert len(requests) == 1
        assert requests[0]["provider"] == settings.tts_provider
        assert requests[0]["authorization"] == "Bearer speech-test-key"
        assert requests[0]["body"]["input"]["text"] == "请先断开设备电源。"
        assert requests[0]["body"]["input"]["rate"] == settings.tts_rate
        assert requests[0]["body"]["input"]["pitch"] == settings.tts_pitch
        assert requests[0]["body"]["input"]["volume"] == settings.tts_volume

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

        monkeypatch.setattr(settings, "tts_segment_characters", 12)
        segmented_id = add_public_reply(
            service["service_ref"],
            "请先断开电源。然后检查底座。最后告诉我灯的颜色。",
        )
        first_segment = client.post(
            f"/api/v1/messages/{segmented_id}/speech-renders?segment=0"
        )
        assert first_segment.status_code == 200
        segment_count = first_segment.json()["segment_count"]
        assert segment_count >= 2
        rendered_text = first_segment.json()["text"]
        for index in range(1, segment_count):
            rendered = client.post(
                f"/api/v1/messages/{segmented_id}/speech-renders?segment={index}"
            )
            assert rendered.status_code == 200
            assert rendered.json()["segment_index"] == index
            assert rendered.json()["segment_count"] == segment_count
            rendered_text += rendered.json()["text"]
        assert rendered_text == "请先断开电源。然后检查底座。最后告诉我灯的颜色。"
        missing_segment = client.post(
            f"/api/v1/messages/{segmented_id}/speech-renders?segment={segment_count}"
        )
        assert missing_segment.status_code == 404
        assert missing_segment.json()["code"] == "SPEECH_SEGMENT_NOT_FOUND"

        failed_id = add_public_reply(service["service_ref"], "供应方失败")
        failed = client.post(f"/api/v1/messages/{failed_id}/speech-renders")
        assert failed.status_code == 503
        assert failed.json()["code"] == "SPEECH_PROVIDER_UNAVAILABLE"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_dashscope_tts_uses_direct_contract_without_internal_provider_header(monkeypatch):
    requests: list[dict] = []
    audio = wav_fixture()

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            requests.append(
                {
                    "body": json.loads(self.rfile.read(size)),
                    "provider": self.headers.get("x-model-provider"),
                    "authorization": self.headers["Authorization"],
                }
            )
            encoded = json.dumps(
                {
                    "output": {
                        "finish_reason": "stop",
                        "audio": {"data": base64.b64encode(audio).decode(), "url": ""},
                    }
                }
            ).encode()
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
    monkeypatch.setattr(settings, "tts_provider", "dashscope")
    monkeypatch.setattr(settings, "tts_api_url", f"http://127.0.0.1:{server.server_port}/tts")
    monkeypatch.setattr(settings, "tts_api_key", "direct-dashscope-key")
    monkeypatch.setattr(settings, "tts_model", "qwen-audio-3.0-tts-flash")
    monkeypatch.setattr(settings, "tts_voice", "qwen-audio-3.0-tts-flash-xiaoxu-test")
    monkeypatch.setattr(settings, "tts_instruction", "自然、亲切、耐心")

    try:
        assert _provider_audio("请先检查设备电源。", settings) == audio
        assert requests[0]["provider"] is None
        assert requests[0]["authorization"] == "Bearer direct-dashscope-key"
        assert requests[0]["body"]["model"] == "qwen-audio-3.0-tts-flash"
        assert requests[0]["body"]["input"]["instruction"] == "自然、亲切、耐心"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    direct_without_key = Settings(
        tts_enabled=True,
        tts_provider="dashscope",
        tts_api_key="",
        llm_api_key="llm-key-must-not-be-reused",
        tts_voice="qwen-audio-3.0-tts-flash-xiaoxu-test",
    )
    assert direct_without_key.effective_tts_api_key == ""
    assert direct_without_key.tts_configured is False


def test_tts_audio_download_rejects_non_audio_content_type():
    audio = wav_fixture()

    def handler(request: httpx.Request) -> httpx.Response:
        content_type = "text/html" if request.url.path.endswith("invalid") else "audio/wav"
        return httpx.Response(200, headers={"Content-Type": content_type}, content=audio)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert _download_audio(client, "https://example.com/audio.wav") == audio
        with pytest.raises(SpeechError) as caught:
            _download_audio(client, "https://example.com/invalid")
    assert caught.value.code == "SPEECH_PROVIDER_INVALID_RESPONSE"


def test_speech_segments_are_bounded_and_keep_sentence_order():
    text = "请先断开设备电源。然后检查充电底座指示灯，并重新插紧电源线。最后告诉我指示灯颜色。"
    segments = speech_segments(text, 18)

    assert len(segments) >= 3
    assert all(1 <= len(segment) <= 18 for segment in segments)
    assert "".join(segments) == text


def test_voice_enrollment_returns_only_valid_voice_id(monkeypatch):
    class Provider:
        def __init__(self, *, timeout):
            assert timeout == 30

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def post(self, url, *, headers, json):
            assert url.endswith("/customization")
            assert headers["Authorization"] == "Bearer enrollment-key"
            assert json["input"]["action"] == "create_voice"
            assert json["input"]["url"] == "https://cdn.example.com/xiaoxu-welcome.mp3"
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "output": {
                        "voice_id": "qwen-audio-3.0-tts-flash-xiaoxu-abc123",
                    },
                    "request_id": "request-test",
                },
            )

    monkeypatch.setattr("app.voice_enrollment.httpx.Client", Provider)
    voice_id = enroll_voice(
        api_url=(
            "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/customization"
        ),
        api_key="enrollment-key",
        sample_url="https://cdn.example.com/xiaoxu-welcome.mp3",
        target_model="qwen-audio-3.0-tts-flash",
        prefix="xiaoxu",
        language="zh",
        preprocess=False,
        timeout=30,
    )
    assert voice_id == "qwen-audio-3.0-tts-flash-xiaoxu-abc123"

    class FailingProvider(Provider):
        def post(self, url, *, headers, json):
            assert headers["Authorization"] == "Bearer enrollment-key"
            assert json["input"]["action"] == "create_voice"
            return httpx.Response(
                400,
                request=httpx.Request("POST", url),
                json={
                    "message": "sensitive provider detail",
                    "request_id": "request-failed",
                },
            )

    monkeypatch.setattr("app.voice_enrollment.httpx.Client", FailingProvider)
    with pytest.raises(EnrollmentError) as caught:
        enroll_voice(
            api_url=(
                "https://dashscope.aliyuncs.com/api/v1/services/audio/tts/customization"
            ),
            api_key="enrollment-key",
            sample_url="https://cdn.example.com/xiaoxu-welcome.mp3",
            target_model="qwen-audio-3.0-tts-flash",
            prefix="xiaoxu",
            language="zh",
            preprocess=False,
            timeout=30,
        )
    assert "request-failed" in str(caught.value)
    assert "sensitive provider detail" not in str(caught.value)
