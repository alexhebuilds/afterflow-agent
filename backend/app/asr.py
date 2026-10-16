"""Authenticated ASR transcription with a provider boundary."""

import base64
import binascii
from uuid import uuid4

import httpx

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
