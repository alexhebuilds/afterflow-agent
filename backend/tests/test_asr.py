"""ASR transcription boundary tests with an isolated provider stub."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_api import identify

from app.asr import transcribe
from app.config import get_settings


def wav_fixture() -> bytes:
    samples = b"\x00\x00" * 16
    return (
        b"RIFF"
        + (36 + len(samples)).to_bytes(4, "little")
        + b"WAVEfmt "
        + (16).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (1).to_bytes(2, "little")
        + (16000).to_bytes(4, "little")
        + (32000).to_bytes(4, "little")
        + (2).to_bytes(2, "little")
        + (16).to_bytes(2, "little")
        + b"data"
        + len(samples).to_bytes(4, "little")
        + samples
    )


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path == "/empty":
            payload = {"output": {"sentence": {"text": ""}}}
        else:
            payload = {
                "output": {
                    "sentence": {
                        "text": "扫地机器人充不上电",
                        "begin_time": 300,
                        "end_time": 1800,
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


def test_asr_transcribes_and_rejects_invalid(client, tmp_path, monkeypatch):
    requests: list[dict] = []

    class RecordingProvider(Provider):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            requests.append(json.loads(self.rfile.read(size)))
            payload = {"output": {"text": "扫地机器人充不上电"}}
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), RecordingProvider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings()
    monkeypatch.setattr(settings, "asr_enabled", True)
    monkeypatch.setattr(settings, "asr_api_url", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(settings, "asr_api_key", "asr-test-key")

    try:
        # Access protected _asr_configured via property
        assert settings.asr_configured is True

        result = transcribe(wav_fixture(), "audio/webm;codecs=opus")
        assert result["status"] == "ready"
        assert result["text"] == "扫地机器人充不上电"
        assert len(result["draft_id"]) == 32
        assert result["voice_acoustic"]["schema_version"] == "voice-acoustic.v1"
        assert result["voice_acoustic"]["decision_eligible"] is False
        assert requests[0]["parameters"] == {"format": "webm"}

        wav = transcribe(wav_fixture(), "audio/wav")
        assert wav["text"] == "扫地机器人充不上电"
        assert requests[1]["parameters"] == {"format": "wav", "sample_rate": 16000}

        server.RequestHandlerClass = Provider
        from app.asr import TranscriptionError

        try:
            transcribe(b"", "audio/webm")
            raise AssertionError("should have raised")
        except TranscriptionError as exc:
            assert exc.code == "ASR_AUDIO_INVALID"

        try:
            transcribe(b"not-audio", "audio/aac")
            raise AssertionError("should have raised")
        except TranscriptionError as exc:
            assert exc.code == "ASR_FORMAT_UNSUPPORTED"

        identify(client)
        unsupported = client.post(
            "/api/v1/transcriptions",
            files={"file": ("recording.aac", b"not-audio", "audio/aac")},
        )
        assert unsupported.status_code == 422
        assert unsupported.json()["code"] == "ASR_FORMAT_UNSUPPORTED"
        oversized = client.post(
            "/api/v1/transcriptions",
            files={"file": ("recording.webm", b"x" * (10 * 1024 * 1024 + 1), "audio/webm")},
        )
        assert oversized.status_code == 422
        assert oversized.json()["code"] == "ASR_AUDIO_INVALID"

    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
