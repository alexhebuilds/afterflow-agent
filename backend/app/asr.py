"""Authenticated ASR transcription with a provider boundary."""

import base64
import binascii
import json
import subprocess
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import certifi
import httpx
import imageio_ffmpeg
import websocket

from app.audio_emotion import analyze_acoustics
from app.config import get_settings

MAX_AUDIO_BYTES = 10 * 1024 * 1024
ALLOWED_FORMATS = frozenset({"audio/webm", "audio/wav", "audio/mp4", "audio/ogg", "audio/mpeg"})
PROVIDER_FORMATS = {
    "audio/webm": "webm",
    "audio/wav": "wav",
    "audio/mp4": "mp4",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
}


def _event(event_type: str, **values) -> str:
    return json.dumps(
        {"event_id": f"event_{uuid4().hex}", "type": event_type, **values},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _realtime_url(base_url: str, model: str) -> str:
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["model"] = model
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _pcm16(audio_bytes: bytes) -> bytes:
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    completed = subprocess.run(
        command,
        input=audio_bytes,
        capture_output=True,
        check=False,
        timeout=12,
    )
    if completed.returncode or not completed.stdout:
        raise TranscriptionError("ASR_AUDIO_INVALID", "录音无法解码，请重新录制")
    return completed.stdout


def _receive_json(connection) -> dict:
    payload = connection.recv()
    if not isinstance(payload, str):
        raise TranscriptionError("ASR_PROVIDER_INVALID_RESPONSE", "语音服务返回了无效响应")
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        raise TranscriptionError(
            "ASR_PROVIDER_INVALID_RESPONSE", "语音服务返回了无效响应"
        ) from exc


def _raise_realtime_error(data: dict) -> None:
    if data.get("type") in {"error", "session.error"}:
        raise TranscriptionError(
            "ASR_PROVIDER_UNAVAILABLE",
            "云端语音识别服务暂不可用，可继续使用文字输入",
        )


def _realtime_transcribe(audio_bytes: bytes) -> str:
    settings = get_settings()
    connection = None
    try:
        connection = websocket.create_connection(
            _realtime_url(settings.asr_api_url, settings.asr_model),
            header=[
                f"Authorization: Bearer {settings.effective_asr_api_key}",
                "OpenAI-Beta: realtime=v1",
            ],
            sslopt={"ca_certs": certifi.where()},
            timeout=settings.asr_timeout,
        )
        connection.send(
            _event(
                "session.update",
                session={
                    "modalities": ["text"],
                    "input_audio_format": "pcm",
                    "sample_rate": 16000,
                    "input_audio_transcription": {"language": "zh"},
                    "turn_detection": None,
                },
            )
        )
        for _ in range(8):
            ready = _receive_json(connection)
            _raise_realtime_error(ready)
            if ready.get("type") == "session.updated":
                break
        else:
            raise TranscriptionError(
                "ASR_PROVIDER_INVALID_RESPONSE", "语音服务未确认会话配置"
            )

        pcm = _pcm16(audio_bytes)
        for offset in range(0, len(pcm), 3200):
            connection.send(
                _event(
                    "input_audio_buffer.append",
                    audio=base64.b64encode(pcm[offset : offset + 3200]).decode(),
                )
            )
        connection.send(_event("input_audio_buffer.commit"))
        connection.send(_event("session.finish"))

        transcript = ""
        for _ in range(256):
            data = _receive_json(connection)
            _raise_realtime_error(data)
            if data.get("type") == "conversation.item.input_audio_transcription.completed":
                transcript = str(data.get("transcript") or data.get("text") or "").strip()
            if data.get("type") == "session.finished":
                break
        if not transcript:
            raise TranscriptionError(
                "ASR_EMPTY_RESULT",
                "语音服务未返回识别结果，可尝试重新录音或使用文字输入",
            )
        return transcript
    except TranscriptionError:
        raise
    except (OSError, ValueError, websocket.WebSocketException, subprocess.SubprocessError) as exc:
        raise TranscriptionError(
            "ASR_PROVIDER_UNAVAILABLE",
            "云端语音识别服务暂不可用，可继续使用文字输入",
        ) from exc
    finally:
        if connection is not None:
            connection.close()


class TranscriptionError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _audio_parameters(audio_bytes: bytes, mime_type: str) -> dict[str, str | int]:
    parameters: dict[str, str | int] = {"format": PROVIDER_FORMATS[mime_type]}
    if mime_type == "audio/wav":
        if len(audio_bytes) < 28 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
            raise TranscriptionError("ASR_AUDIO_INVALID", "WAV 录音内容无效，请重新录制")
        sample_rate = int.from_bytes(audio_bytes[24:28], "little")
        if sample_rate < 8000 or sample_rate > 192000:
            raise TranscriptionError("ASR_AUDIO_INVALID", "WAV 录音采样率无效，请重新录制")
        parameters["sample_rate"] = sample_rate
    return parameters


def _provider_transcribe(audio_bytes: bytes, mime_type: str) -> str:
    settings = get_settings()
    if settings.asr_provider == "dashscope_realtime":
        return _realtime_transcribe(audio_bytes)
    encoded = base64.b64encode(audio_bytes).decode()
    data_url = f"data:{mime_type};base64,{encoded}"
    try:
        with httpx.Client(timeout=settings.asr_timeout) as client:
            response = client.post(
                settings.asr_api_url,
                headers={
                    "Authorization": f"Bearer {settings.effective_asr_api_key}",
                    "Content-Type": "application/json",
                    "x-model-provider": settings.asr_provider,
                },
                json={
                    "model": settings.asr_model,
                    "input": {
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "input_audio",
                                        "input_audio": {"data": data_url},
                                    }
                                ],
                            }
                        ]
                    },
                    "parameters": _audio_parameters(audio_bytes, mime_type),
                },
            )
            response.raise_for_status()
            body = response.json()
            sentence = body.get("sentence") or body.get("output", {}).get("sentence") or {}
            text = str(
                body.get("text")
                or body.get("output", {}).get("text")
                or sentence.get("text", "")
            ).strip()
            if not text:
                raise TranscriptionError(
                    "ASR_EMPTY_RESULT",
                    "语音服务未返回识别结果，可尝试重新录音或使用文字输入",
                )
            return text
    except TranscriptionError:
        raise
    except (httpx.HTTPError, KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise TranscriptionError(
            "ASR_PROVIDER_UNAVAILABLE",
            "云端语音识别服务暂不可用，可继续使用文字输入",
        ) from exc


def transcribe(audio_bytes: bytes, mime_type: str) -> dict:
    settings = get_settings()
    if not settings.asr_configured:
        raise TranscriptionError(
            "ASR_NOT_CONFIGURED",
            "云端语音识别服务尚未配置",
        )
    if not audio_bytes or len(audio_bytes) > MAX_AUDIO_BYTES:
        raise TranscriptionError(
            "ASR_AUDIO_INVALID",
            f"录音文件过大或无效，单次录音最多支持 {MAX_AUDIO_BYTES // (1024 * 1024)} MB",
        )
    normalized_mime = mime_type.split(";", 1)[0].strip().lower()
    if normalized_mime not in ALLOWED_FORMATS:
        raise TranscriptionError(
            "ASR_FORMAT_UNSUPPORTED",
            f"不支持的音频格式：{mime_type}",
        )
    text = _provider_transcribe(audio_bytes, normalized_mime)
    draft_id = uuid4().hex
    return {
        "draft_id": draft_id,
        "text": text,
        "status": "ready",
        "voice_acoustic": analyze_acoustics(audio_bytes, text),
    }
