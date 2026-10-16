"""Authenticated TTS rendering with a provider boundary and durable audio cache."""

import base64
import binascii
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin, urlparse

import certifi
import dashscope
import httpx
from dashscope.audio.tts_v2 import AudioFormat, SpeechSynthesizer

from app.config import Settings, get_settings
from app.db import Message, Service, SessionLocal

MAX_AUDIO_BYTES = 20 * 1024 * 1024
ALLOWED_AUDIO_CONTENT_TYPES = {
    "application/octet-stream",
    "audio/wav",
    "audio/wave",
    "audio/x-wav",
}
SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?；;\n])")
CLAUSE_BOUNDARY = re.compile(r"(?<=[，,、：:])")
DASHSCOPE_LOCK = threading.Lock()

# websocket-client does not automatically use certifi on every Python/macOS
# installation. Preserve an operator-supplied CA bundle and otherwise use the
# maintained Mozilla trust store rather than disabling TLS verification.
os.environ.setdefault("WEBSOCKET_CLIENT_CA_BUNDLE", certifi.where())


class SpeechError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _digest(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _join_segment(left: str, right: str) -> str:
    separator = " " if left[-1:].isascii() and right[:1].isascii() else ""
    return f"{left}{separator}{right}"


def speech_segments(text: str, max_characters: int) -> list[str]:
    normalized = text.strip()
    if not normalized:
        return []
    atoms: list[str] = []
    for sentence in SENTENCE_BOUNDARY.split(normalized):
        sentence = sentence.strip()
        if not sentence:
            continue
        clauses = [sentence] if len(sentence) <= max_characters else CLAUSE_BOUNDARY.split(sentence)
        for clause in clauses:
            clause = clause.strip()
            if not clause:
                continue
            atoms.extend(
                clause[offset : offset + max_characters]
                for offset in range(0, len(clause), max_characters)
            )

    segments: list[str] = []
    current = ""
    for atom in atoms:
        candidate = _join_segment(current, atom) if current else atom
        if current and len(candidate) > max_characters:
            segments.append(current)
            current = atom
        else:
            current = candidate
    if current:
        segments.append(current)
    return segments


def _cache_paths(settings: Settings, audio_key: str, media_id: str) -> tuple[Path, Path, Path]:
    root = Path(settings.tts_cache_dir)
    audio = root / "audio" / f"{audio_key}.wav"
    metadata = root / "renders" / f"{media_id}.json"
    lock = root / "locks" / f"{audio_key}.lock"
    for folder in (audio.parent, metadata.parent, lock.parent):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)
    return audio, metadata, lock


@contextmanager
def _exclusive_lock(path: Path):
    with path.open("a+b") as handle:
        path.chmod(0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: Path, data: bytes) -> None:
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        temporary.write_bytes(data)
        temporary.chmod(0o600)
        temporary.replace(path)
        path.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)


def _valid_wav(data: bytes) -> bool:
    return (
        12 <= len(data) <= MAX_AUDIO_BYTES
        and data[:4] == b"RIFF"
        and data[8:12] == b"WAVE"
    )


def _valid_wav_file(path: Path) -> bool:
    if not path.is_file() or not 12 <= path.stat().st_size <= MAX_AUDIO_BYTES:
        return False
    with path.open("rb") as handle:
        return _valid_wav(handle.read(12))


def _audio_url(raw: str) -> str:
    value = raw.strip()
    if value and "://" not in value:
        value = f"https://{value}"
    elif value.startswith("http://"):
        value = f"https://{value.removeprefix('http://')}"
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务返回了无效音频地址")
    if parsed.hostname.lower() == "localhost":
        raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务返回了无效音频地址")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务返回了无效音频地址")
    return value


def _download_audio(client: httpx.Client, url: str) -> bytes:
    current = _audio_url(url)
    for _ in range(6):
        chunks: list[bytes] = []
        size = 0
        with client.stream("GET", current, follow_redirects=False) as response:
            if response.is_redirect:
                location = response.headers.get("location", "")
                if not location:
                    raise SpeechError(
                        "SPEECH_PROVIDER_INVALID_RESPONSE",
                        "语音服务返回了无效音频地址",
                    )
                current = _audio_url(urljoin(str(response.url), location))
                continue
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type not in ALLOWED_AUDIO_CONTENT_TYPES:
                raise SpeechError(
                    "SPEECH_PROVIDER_INVALID_RESPONSE",
                    "语音服务返回了无效音频类型",
                )
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError as exc:
                    raise SpeechError(
                        "SPEECH_PROVIDER_INVALID_RESPONSE",
                        "语音服务返回了无效音频长度",
                    ) from exc
                if declared_size > MAX_AUDIO_BYTES:
                    raise SpeechError(
                        "SPEECH_AUDIO_TOO_LARGE",
                        "语音服务返回的音频超过大小限制",
                    )
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_AUDIO_BYTES:
                    raise SpeechError(
                        "SPEECH_AUDIO_TOO_LARGE",
                        "语音服务返回的音频超过大小限制",
                    )
                chunks.append(chunk)
            return b"".join(chunks)
    raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务音频地址重定向次数过多")


def _provider_headers(settings: Settings) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {settings.effective_tts_api_key}",
        "Content-Type": "application/json",
    }
    if settings.tts_provider != "dashscope":
        headers["x-model-provider"] = settings.tts_provider
    return headers


EMOTION_SPEECH_STYLES = {
    "standard": (1.0, 1.0, ""),
    "comfort_first": (0.92, 0.96, "语气温和、共情、耐心，避免夸张表演"),
    "rapid_resolution": (0.98, 0.98, "语气沉稳、清晰、简洁，先安抚再给出行动"),
    "escalation_alert": (0.90, 0.95, "语气平静、克制、真诚，明确表达重视并避免刺激"),
}


def _speech_style(message: Message) -> str:
    with SessionLocal() as db:
        service = db.get(Service, message.session_id)
        strategy = ((service.agent_state.get("emotion") or {}).get("strategy") or {}).get(
            "code", "standard"
        ) if service else "standard"
    return strategy if strategy in EMOTION_SPEECH_STYLES else "standard"


def _effective_speech_settings(settings: Settings, style: str) -> dict[str, object]:
    rate_factor, pitch_factor, style_instruction = EMOTION_SPEECH_STYLES.get(
        style, EMOTION_SPEECH_STYLES["standard"]
    )
    configured_instruction = settings.tts_instruction.strip()
    instruction = "；".join(
        value for value in (configured_instruction, style_instruction) if value
    )
    return {
        "rate": round(max(0.5, min(2.0, settings.tts_rate * rate_factor)), 3),
        "pitch": round(max(0.5, min(2.0, settings.tts_pitch * pitch_factor)), 3),
        "volume": settings.tts_volume,
        "instruction": instruction,
    }


def _provider_payload(text: str, settings: Settings, style: str = "standard") -> dict:
    effective = _effective_speech_settings(settings, style)
    audio_input: dict[str, object] = {
        "text": text,
        "voice": settings.tts_voice,
        "format": "wav",
        "sample_rate": 24000,
        "rate": effective["rate"],
        "pitch": effective["pitch"],
        "volume": effective["volume"],
    }
    if instruction := effective["instruction"]:
        audio_input["instruction"] = instruction
    return {"model": settings.tts_model, "input": audio_input}


def _dashscope_ws_audio(text: str, settings: Settings, style: str) -> bytes:
    effective = _effective_speech_settings(settings, style)
    instruction = str(effective["instruction"])[:128] or None
    try:
        # The SDK keeps its API key in module state. Serialize the small critical
        # section so requests using different configured credentials cannot race.
        with DASHSCOPE_LOCK:
            previous_key = dashscope.api_key
            dashscope.api_key = settings.effective_tts_api_key
            try:
                synthesizer = SpeechSynthesizer(
                    model=settings.tts_model,
                    voice=settings.tts_voice,
                    format=AudioFormat.WAV_24000HZ_MONO_16BIT,
                    volume=settings.tts_volume,
                    speech_rate=effective["rate"],
                    pitch_rate=effective["pitch"],
                    instruction=instruction,
                    language_hints=["zh", "en"],
                    url=settings.tts_api_url,
                )
                data = synthesizer.call(
                    text,
                    timeout_millis=round(settings.tts_timeout * 1000),
                )
            finally:
                dashscope.api_key = previous_key
    except Exception as exc:
        raise SpeechError(
            "SPEECH_PROVIDER_UNAVAILABLE",
            "云端语音服务暂不可用，可继续使用文字",
        ) from exc
    if not isinstance(data, bytes):
        raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务未返回音频")
    return data


def _response_audio(response: httpx.Response, client: httpx.Client, settings: Settings) -> bytes:
    try:
        payload = response.json()
        output = payload["output"]
        if not isinstance(output, dict):
            raise TypeError
        if settings.tts_provider == "dashscope" and output.get("finish_reason") != "stop":
            raise ValueError
        audio = output["audio"]
        if not isinstance(audio, dict):
            raise TypeError
        encoded = str(audio.get("data") or "").strip()
        url = str(audio.get("url") or "").strip()
    except (KeyError, TypeError, ValueError) as exc:
        raise SpeechError(
            "SPEECH_PROVIDER_INVALID_RESPONSE",
            "语音服务返回了无效响应",
        ) from exc

    if encoded:
        try:
            return base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SpeechError(
                "SPEECH_PROVIDER_INVALID_RESPONSE",
                "语音服务返回了无效音频数据",
            ) from exc
    if url:
        return _download_audio(client, url)
    raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务未返回音频")


def _provider_audio(text: str, settings: Settings, style: str = "standard") -> bytes:
    if settings.tts_provider == "dashscope_ws":
        data = _dashscope_ws_audio(text, settings, style)
        if not _valid_wav(data):
            raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务未返回有效 WAV 音频")
        return data
    try:
        with httpx.Client(timeout=settings.tts_timeout) as client:
            response = client.post(
                settings.tts_api_url,
                headers=_provider_headers(settings),
                json=_provider_payload(text, settings, style),
            )
            response.raise_for_status()
            data = _response_audio(response, client, settings)
    except SpeechError:
        raise
    except (httpx.HTTPError, TypeError, ValueError) as exc:
        raise SpeechError(
            "SPEECH_PROVIDER_UNAVAILABLE",
            "云端语音服务暂不可用，可继续使用文字",
        ) from exc
    if not _valid_wav(data):
        raise SpeechError("SPEECH_PROVIDER_INVALID_RESPONSE", "语音服务未返回有效 WAV 音频")
    return data


def render_message(message: Message, segment_index: int = 0) -> dict:
    settings = get_settings()
    if not settings.tts_configured:
        raise SpeechError(
            "SPEECH_NOT_CONFIGURED",
            "云端语音服务尚未配置，可继续使用文字或浏览器朗读",
        )
    if message.role not in {"ai", "human", "system"}:
        raise SpeechError("SPEECH_SOURCE_NOT_ALLOWED", "只能朗读已确认的公开回复")
    if not message.content or len(message.content) > settings.tts_max_characters:
        raise SpeechError(
            "SPEECH_TEXT_TOO_LONG",
            f"单次云端朗读最多支持 {settings.tts_max_characters} 个字符",
        )
    segments = speech_segments(message.content, settings.tts_segment_characters)
    if segment_index >= len(segments):
        raise SpeechError("SPEECH_SEGMENT_NOT_FOUND", "语音分句不存在")
    segment_text = segments[segment_index]
    style = _speech_style(message)
    effective = _effective_speech_settings(settings, style)

    audio_key = _digest(
        {
            "version": 4,
            "model": settings.tts_model,
            "provider": settings.tts_provider,
            "voice": settings.tts_voice,
            "emotion_style": style,
            **effective,
            "format": "wav",
            "sample_rate": 24000,
            "text": segment_text,
        }
    )
    media_id = _digest(
        {
            "version": 4,
            "message_id": message.id,
            "segment_index": segment_index,
            "audio_key": audio_key,
        }
    )
    audio_path, metadata_path, lock_path = _cache_paths(settings, audio_key, media_id)
    cached = False
    with _exclusive_lock(lock_path):
        if _valid_wav_file(audio_path):
            cached = True
        else:
            _atomic_write(audio_path, _provider_audio(segment_text, settings, style))
        metadata = {
            "version": 4,
            "media_id": media_id,
            "message_id": message.id,
            "session_id": message.session_id,
            "audio_key": audio_key,
            "segment_index": segment_index,
            "segment_count": len(segments),
            "provider": settings.tts_provider,
            "model": settings.tts_model,
            "voice": settings.tts_voice,
            "emotion_style": style,
            "format": "wav",
        }
        _atomic_write(
            metadata_path,
            json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode(),
        )
    return {
        "media_id": media_id,
        "url": f"/api/v1/speech-renders/{media_id}",
        "status": "ready",
        "source": "api_tts",
        "format": "wav",
        "cached": cached,
        "text": segment_text,
        "segment_index": segment_index,
        "segment_count": len(segments),
    }


def cached_render(media_id: str) -> tuple[dict, Path] | None:
    if len(media_id) != 64 or any(character not in "0123456789abcdef" for character in media_id):
        return None
    settings = get_settings()
    root = Path(settings.tts_cache_dir)
    metadata_path = root / "renders" / f"{media_id}.json"
    try:
        metadata = json.loads(metadata_path.read_text())
        audio_key = metadata["audio_key"]
        expected = _digest(
            {
                "version": metadata["version"],
                "message_id": metadata["message_id"],
                **(
                    {"segment_index": metadata["segment_index"]}
                    if metadata["version"] >= 3
                    else {}
                ),
                "audio_key": audio_key,
            }
        )
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None
    if expected != media_id or len(audio_key) != 64:
        return None
    audio_path = root / "audio" / f"{audio_key}.wav"
    if not _valid_wav_file(audio_path):
        return None
    return metadata, audio_path
