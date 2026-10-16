"""Detect the buyer's reply language and localize finalized AI responses."""

from __future__ import annotations

import asyncio
import json
import logging
import re

from app.agent.provider import ProviderError, plain_text
from app.config import get_settings

log = logging.getLogger(__name__)

_LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$")
_TRANSLATE_PROMPT = (
    "Translate the finalized customer-support reply into the requested BCP-47 language. "
    "Preserve product names, model numbers, order numbers, error codes, URLs, Markdown, "
    "citations, and factual meaning exactly. Do not add instructions, promises, explanations, "
    "or facts. Return only the translated reply text."
)


def normalize_language(code: str) -> str:
    normalized = re.sub(r"\s+", "", str(code or "")).replace("_", "-").lower()
    return normalized if _LANGUAGE_CODE.fullmatch(normalized) else "en"


def language_family(code: str) -> str:
    return normalize_language(code).split("-", 1)[0]


def locale_for_language(code: str) -> str:
    return "zh-CN" if language_family(code) == "zh" else "en"


def detect_response_language(text: str) -> str:
    """Cheap fallback used when the understanding model is unavailable."""

    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh-CN"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    if re.search(r"[\u0e00-\u0e7f]", text):
        return "th"
    if re.search(r"[\u0370-\u03ff]", text):
        return "el"
    if re.search(r"[\u0590-\u05ff]", text):
        return "he"
    return "en"


async def localize_response(response: dict) -> dict:
    """Translate only languages not already covered by deterministic zh/en templates."""

    target = normalize_language(response.get("response_language") or response.get("locale"))
    if language_family(target) in {"zh", "en"}:
        return response
    text = str(response.get("content") or "").strip()
    if not text:
        return response
    settings = get_settings()
    payload = json.dumps(
        {"target_language": target, "reply": text},
        ensure_ascii=False,
    )
    for attempt in range(max(1, settings.llm_translate_max_attempts)):
        try:
            result = await plain_text(
                _TRANSLATE_PROMPT,
                payload,
                role="translate",
                max_tokens=2048,
                timeout=settings.llm_translate_timeout,
            )
            translated = result.content.strip()
            if translated:
                return {**response, "content": translated}
        except ProviderError as exc:
            log.warning("response localization attempt %s failed: %s", attempt + 1, exc)
        if attempt + 1 < settings.llm_translate_max_attempts:
            await asyncio.sleep(settings.llm_retry_base_seconds * (2**attempt))
    return response
