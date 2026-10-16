"""Authenticated ASR transcription with a provider boundary."""

import base64
import binascii
from uuid import uuid4

import httpx

from app.config import get_settings

MAX_AUDIO_BYTES = 10 * 1024 * 1024
ALLOWED_FORMATS = frozenset({"audio/webm", "audio/wav", "audio/mp4", "audio/ogg", "audio/mpeg"})


class TranscriptionError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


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
                    "parameters": {"format": "wav", "sample_rate": 16000},
                },
            )
            response.raise_for_status()
            body = response.json()
            sentence = body.get("sentence") or body.get("output", {}).get("sentence") or {}
            text = sentence.get("text", "").strip()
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
    }
