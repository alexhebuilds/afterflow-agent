"""DashScope voice enrollment protocol with redacted provider failures."""

import ipaddress
import re
from urllib.parse import urlparse

import httpx

VOICE_PREFIX = re.compile(r"^[A-Za-z0-9]{1,10}$")


class EnrollmentError(RuntimeError):
    pass


def _public_https_url(value: str, label: str) -> str:
    parsed = urlparse(value.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.hostname.lower() == "localhost"
    ):
        raise EnrollmentError(f"{label} must be a public HTTPS URL")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise EnrollmentError(f"{label} must be a public HTTPS URL")
    return value.strip()


def _request_id(response: httpx.Response) -> str:
    try:
        value = response.json().get("request_id", "")
    except (TypeError, ValueError):
        return ""
    return str(value)[:128]


def enroll_voice(
    *,
    api_url: str,
    api_key: str,
    sample_url: str,
    target_model: str,
    prefix: str,
    language: str,
    preprocess: bool,
    timeout: float,
) -> str:
    endpoint = _public_https_url(api_url, "enrollment API URL")
    sample = _public_https_url(sample_url, "sample URL")
    if not api_key:
        raise EnrollmentError("TTS_API_KEY or DASHSCOPE_API_KEY is required")
    if not VOICE_PREFIX.fullmatch(prefix):
        raise EnrollmentError("prefix must contain 1-10 ASCII letters or digits")
    if not target_model.strip():
        raise EnrollmentError("target model is required")

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "voice-enrollment",
                    "input": {
                        "action": "create_voice",
                        "target_model": target_model,
                        "prefix": prefix,
                        "url": sample,
                        "language_hints": [language],
                        "max_prompt_audio_length": 10.0,
                        "enable_preprocess": preprocess,
                        "enable_volume_normalization": "false",
                    },
                },
            )
            response.raise_for_status()
            payload = response.json()
            voice_id = str(payload["output"]["voice_id"]).strip()
    except httpx.HTTPStatusError as exc:
        request_id = _request_id(exc.response)
        suffix = f", request_id={request_id}" if request_id else ""
        raise EnrollmentError(
            f"voice enrollment failed (HTTP {exc.response.status_code}{suffix})"
        ) from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise EnrollmentError("voice enrollment failed without a valid response") from exc

    if not voice_id or not voice_id.startswith(f"{target_model}-{prefix}-"):
        raise EnrollmentError("voice enrollment returned an invalid voice_id")
    return voice_id
