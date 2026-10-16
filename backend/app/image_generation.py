"""Physically isolated non-evidence image generation for content assets."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import ipaddress
import json
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, UnidentifiedImageError

from app.config import get_settings

MAX_GENERATED_IMAGE_BYTES = 20 * 1024 * 1024
MAX_INPUT_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}


class ImageGenerationError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _safe_url(raw: str) -> str:
    value = raw.strip()
    if value and "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务返回无效地址")
    if parsed.hostname.lower() == "localhost":
        raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务返回无效地址")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务返回无效地址")
    return value


def _download(client: httpx.Client, raw_url: str) -> bytes:
    current = _safe_url(raw_url)
    for _ in range(6):
        with client.stream("GET", current, follow_redirects=False) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    break
                current = _safe_url(urljoin(str(response.url), location))
                continue
            response.raise_for_status()
            chunks = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_GENERATED_IMAGE_BYTES:
                    raise ImageGenerationError(
                        "IMAGE_PROVIDER_RESULT_TOO_LARGE", "生成图片超过大小限制"
                    )
                chunks.append(chunk)
            return b"".join(chunks)
    raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务重定向异常")


def _validated_image(data: bytes) -> tuple[bytes, str, str]:
    if not data or len(data) > MAX_GENERATED_IMAGE_BYTES:
        raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务未返回有效图片")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
            mime = Image.MIME.get(image.format, "")
    except (OSError, SyntaxError, UnidentifiedImageError) as exc:
        raise ImageGenerationError(
            "IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务未返回有效图片"
        ) from exc
    if mime not in ALLOWED_IMAGE_MIMES:
        raise ImageGenerationError("IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务返回不支持的图片")
    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime]
    return data, mime, extension


def _input_data_url(value: str) -> str:
    try:
        prefix, encoded = value.split(",", 1)
        mime = prefix.removeprefix("data:").split(";", 1)[0].lower()
        if not prefix.endswith(";base64") or mime not in ALLOWED_IMAGE_MIMES:
            raise ValueError
        decoded = base64.b64decode(encoded, validate=True)
        if len(decoded) > MAX_INPUT_IMAGE_BYTES:
            raise ValueError
        _validated_image(decoded)
    except (ValueError, binascii.Error, ImageGenerationError) as exc:
        raise ImageGenerationError(
            "IMAGE_INPUT_INVALID", "参考图片必须是 base64 内联的 JPG、PNG 或 WebP"
        ) from exc
    return value


def _response_image(response: httpx.Response, client: httpx.Client) -> tuple[bytes, dict]:
    try:
        payload = response.json()
        item = payload["data"][0]
        if not isinstance(item, dict):
            raise TypeError
        encoded = str(item.get("b64_json") or "").strip()
        url = str(item.get("url") or "").strip()
        if encoded:
            data = base64.b64decode(encoded, validate=True)
        elif url:
            data = _download(client, url)
        else:
            raise KeyError
        trace = {
            "created": payload.get("created"),
            "model": payload.get("model"),
            "size": payload.get("size"),
            "usage": payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
        }
        return data, trace
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise ImageGenerationError(
            "IMAGE_PROVIDER_INVALID_RESPONSE", "生图服务返回了无效响应"
        ) from exc


def generate_content_image(
    prompt: str,
    purpose: str,
    size: str,
    input_image: str | None = None,
) -> dict:
    settings = get_settings()
    if not settings.image_generation_configured:
        raise ImageGenerationError("IMAGE_GENERATION_NOT_CONFIGURED", "生图服务尚未配置")
    payload = {
        "model": settings.image_generation_model,
        "prompt": prompt,
        "response_format": "b64_json",
        "size": size,
        "stream": False,
        "watermark": True,
    }
    if input_image:
        payload["image"] = _input_data_url(input_image)
    try:
        with httpx.Client(timeout=settings.image_generation_timeout) as client:
            response = client.post(
                settings.image_generation_api_url,
                headers={
                    "Authorization": f"Bearer {settings.effective_image_generation_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            data, provider_trace = _response_image(response, client)
    except ImageGenerationError:
        raise
    except httpx.HTTPError as exc:
        raise ImageGenerationError(
            "IMAGE_PROVIDER_UNAVAILABLE", "生图服务暂不可用"
        ) from exc
    data, mime, extension = _validated_image(data)
    content_id = hashlib.sha256(data).hexdigest()
    root = Path(settings.generated_content_dir)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    image_path = root / f"{content_id}.{extension}"
    metadata_path = root / f"{content_id}.json"
    if not image_path.exists():
        image_path.write_bytes(data)
        image_path.chmod(0o600)
    metadata = {
        "schema_version": "generated-content.v1",
        "content_id": content_id,
        "mime": mime,
        "purpose": purpose,
        "classification": "non_evidence",
        "evidence_eligible": False,
        "decision_eligible": False,
        "provider": provider_trace,
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, sort_keys=True))
    metadata_path.chmod(0o600)
    return {
        "content_id": content_id,
        "url": f"/api/v1/content-images/{content_id}",
        "mime": mime,
        "purpose": purpose,
        "classification": "non_evidence",
        "evidence_eligible": False,
        "decision_eligible": False,
        "model": settings.image_generation_model,
    }


def generated_content(content_id: str) -> tuple[dict, Path] | None:
    if len(content_id) != 64 or any(c not in "0123456789abcdef" for c in content_id):
        return None
    root = Path(get_settings().generated_content_dir)
    metadata_path = root / f"{content_id}.json"
    try:
        metadata = json.loads(metadata_path.read_text())
        if (
            metadata.get("content_id") != content_id
            or metadata.get("classification") != "non_evidence"
            or metadata.get("evidence_eligible") is not False
            or metadata.get("decision_eligible") is not False
        ):
            return None
        extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[
            metadata["mime"]
        ]
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None
    path = root / f"{content_id}.{extension}"
    return (metadata, path) if path.is_file() else None
