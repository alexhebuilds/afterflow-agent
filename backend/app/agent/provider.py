"""One observable provider boundary for routed text, image and video calls."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

import httpx
from PIL import Image, ImageOps

from app.agent.behavior_contract import (
    behavior_contract_ref,
    compile_prompt_rules,
    compile_structured_prompt,
    prompt_profile_for_schema,
)
from app.agent.observability import emit_observation
from app.config import Settings, get_settings
from app.model_registry import ModelRole, ModelSpec, Protocol, model_for_role, model_spec


class ProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProviderResult:
    content: str
    status_code: int
    model: str
    protocol: Protocol
    role: ModelRole
    usage: dict[str, int]
    latency_ms: int
    candidate_only: bool


def _validate_structured_content(schema, content: str):
    """Accept a JSON object wrapped in a model-added Markdown fence.

    Some gateway models ignore the native structured-output flag but otherwise
    return a valid schema object inside a JSON code fence. The boundary remains
    strict: prose-only or schema-invalid payloads still fail validation.
    """
    candidate = content.strip()
    if candidate.startswith("```"):
        first_newline = candidate.find("\n")
        if first_newline >= 0:
            candidate = candidate[first_newline + 1 :]
        if candidate.rstrip().endswith("```"):
            candidate = candidate.rstrip()[:-3].rstrip()
    return schema.model_validate_json(candidate)


def _item_path(item, settings: Settings) -> Path:
    return (
        Path(getattr(item, "path", ""))
        if getattr(item, "path", "")
        else Path(settings.upload_dir) / item.id
    )


def _prepared_image(item, settings: Settings) -> dict:
    with Image.open(_item_path(item, settings)) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        if image.mode != "RGB":
            background = Image.new("RGB", image.size, "white")
            if "A" in image.getbands():
                background.paste(image, mask=image.getchannel("A"))
            else:
                background.paste(image.convert("RGB"))
            image = background
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=88, optimize=True)
    encoded = base64.b64encode(output.getvalue()).decode()
    return {
        "type": "image_url",
        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
    }


def _prepared_video(item, settings: Settings) -> dict:
    data = _item_path(item, settings).read_bytes()
    if not data or len(data) > 25 * 1024 * 1024:
        raise ProviderError("VIDEO_DIRECT_INPUT_INVALID")
    mime = str(getattr(item, "mime", "") or "").split(";", 1)[0].lower()
    if mime not in {"video/mp4", "video/webm"}:
        raise ProviderError("VIDEO_DIRECT_FORMAT_UNSUPPORTED")
    encoded = base64.b64encode(data).decode()
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{encoded}"},
    }


def _endpoint(settings: Settings, protocol: Protocol) -> str:
    base = settings.llm_base_url.rstrip("/")
    if protocol == "anthropic" and base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return f"{base}/{'messages' if protocol == 'anthropic' else 'chat/completions'}"


def _usage(payload: dict, protocol: Protocol) -> dict[str, int]:
    raw = payload.get("usage") or {}
    if protocol == "anthropic":
        prompt = raw.get("input_tokens")
        completion = raw.get("output_tokens")
        result = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion
            if isinstance(prompt, int) and isinstance(completion, int)
            else None,
        }
    else:
        result = {
            key: raw.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        }
    return {key: value for key, value in result.items() if isinstance(value, int)}


def _content(payload: dict, protocol: Protocol) -> str:
    if protocol == "openai":
        return str(payload["choices"][0]["message"]["content"])
    blocks = payload["content"]
    if not isinstance(blocks, list):
        raise TypeError
    return "".join(str(block.get("text", "")) for block in blocks if block.get("type") == "text")


def _anthropic_parts(parts: list[dict]) -> list[dict]:
    converted = []
    for part in parts:
        if part["type"] == "text":
            converted.append(part)
            continue
        url = str(part["image_url"]["url"])
        prefix, encoded = url.split(",", 1)
        media_type = prefix.removeprefix("data:").split(";", 1)[0]
        if not media_type.startswith("image/"):
            raise ProviderError("ANTHROPIC_VIDEO_DIRECT_UNSUPPORTED")
        converted.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": encoded,
                },
            }
        )
    return converted


def _request_payload(
    spec: ModelSpec,
    protocol: Protocol,
    prompt: str,
    parts: list[dict],
    *,
    max_tokens: int,
    structured_output: bool,
) -> dict:
    bounded_output = min(max_tokens, spec.max_output_tokens or max_tokens)
    if protocol == "anthropic":
        return {
            "model": spec.request_model_id(protocol),
            "system": prompt,
            "max_tokens": bounded_output,
            "temperature": 0,
            "messages": [{"role": "user", "content": _anthropic_parts(parts)}],
        }
    payload = {
        "model": spec.request_model_id(protocol),
        "temperature": 0,
        "max_tokens": bounded_output,
        "messages": [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": parts if len(parts) > 1 else parts[0]["text"],
            },
        ],
    }
    if structured_output:
        payload["response_format"] = {"type": "json_object"}
    return payload


async def _call(
    *,
    prompt: str,
    parts: list[dict],
    role: ModelRole,
    required: str,
    max_tokens: int,
    structured_output: bool,
    explicit_model: str | None = None,
    explicit_protocol: Protocol | None = None,
    candidate_only: bool = False,
    timeout: float | None = None,
) -> ProviderResult:
    settings = get_settings()
    if explicit_model:
        spec = model_spec(explicit_model, settings)
        protocol = explicit_protocol or settings.llm_protocol
        if required not in spec.capabilities:
            raise ProviderError(f"MODEL_CAPABILITY_UNSUPPORTED:{explicit_model}:{required}")
        spec.request_model_id(protocol)
    else:
        try:
            spec, protocol = model_for_role(settings, role, required=required)  # type: ignore[arg-type]
        except ValueError as exc:
            raise ProviderError(str(exc)) from None
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    started = monotonic()
    async with httpx.AsyncClient(
        timeout=timeout or settings.llm_timeout,
        trust_env=False,
    ) as client:
        response = await client.post(
            _endpoint(settings, protocol),
            headers=headers,
            json=_request_payload(
                spec,
                protocol,
                prompt,
                parts,
                max_tokens=max_tokens,
                structured_output=structured_output,
            ),
        )
        response.raise_for_status()
        payload = response.json()
    return ProviderResult(
        content=_content(payload, protocol),
        status_code=response.status_code,
        model=spec.model_id,
        protocol=protocol,
        role=role,
        usage=_usage(payload, protocol),
        latency_ms=round((monotonic() - started) * 1000),
        candidate_only=candidate_only,
    )


def _runtime_usage(runtime, result: ProviderResult, *, prompt_profile: str) -> None:
    emit_observation(
        name="llm.generation",
        as_type="generation",
        input_data={"role": result.role, "prompt_profile": prompt_profile},
        output={"status_code": result.status_code},
        metadata={"model": result.model, "protocol": result.protocol, "latency_ms": result.latency_ms, **result.usage},
    )
    runtime.provider_usage(
        {
            **result.usage,
            "_traceweave": {
                "model": result.model,
                "status_code": result.status_code,
                "protocol": result.protocol,
                "role": result.role,
                "latency_ms": result.latency_ms,
                "candidate_only": result.candidate_only,
                "prompt_profile": prompt_profile,
                "behavior_contract": behavior_contract_ref(),
            },
        }
    )


async def structured(
    schema,
    instruction,
    data,
    runtime,
    images=(),
    videos=(),
    *,
    role: ModelRole | None = None,
    profile: str = "default",
):
    settings = get_settings()
    if profile == "category":
        explicit_model = (
            settings.llm_identify_model or settings.llm_understand_model or settings.llm_model
        )
        timeout = settings.llm_identify_timeout
        attempts = 1
        max_tokens = 512
    elif profile == "understanding":
        explicit_model = settings.llm_understand_model or settings.llm_model
        timeout = settings.llm_understand_timeout
        attempts = max(1, settings.llm_understand_max_attempts)
        max_tokens = settings.llm_understand_max_tokens
    elif profile == "material":
        explicit_model = (
            settings.llm_material_model
            or settings.llm_understand_model
            or settings.llm_model
        )
        timeout = settings.llm_material_timeout
        attempts = max(1, settings.llm_material_max_attempts)
        max_tokens = min(settings.llm_understand_max_tokens, 1800)
    else:
        explicit_model = None
        timeout = settings.llm_timeout
        attempts = max(1, settings.llm_max_attempts)
        max_tokens = 1800
    prepared_images = [_prepared_image(item, settings) for item in images]
    prepared_videos = [_prepared_video(item, settings) for item in videos]
    selected_role: ModelRole = role or (
        "video" if prepared_videos else "vision" if prepared_images else "primary"
    )
    required = "video" if prepared_videos else "vision" if prepared_images else "text"
    parts = [
        {"type": "text", "text": json.dumps(data, ensure_ascii=False)},
        *prepared_images,
        *prepared_videos,
    ]
    prompt_profile = prompt_profile_for_schema(schema)
    prompt = compile_structured_prompt(schema, instruction)
    for attempt in range(attempts):
        runtime.consume("model")
        try:
            result = await _call(
                prompt=prompt,
                parts=parts,
                role=selected_role,
                required=required,
                max_tokens=max_tokens,
                structured_output=True,
                explicit_model=explicit_model,
                timeout=timeout,
            )
            parsed = _validate_structured_content(schema, result.content)
            _runtime_usage(runtime, result, prompt_profile=prompt_profile)
            runtime.guard()
            return parsed
        except (httpx.HTTPError, KeyError, ValueError, TypeError, ProviderError) as exc:
            runtime.guard()
            retryable_http = isinstance(exc, httpx.TransportError) or (
                isinstance(exc, httpx.HTTPStatusError)
                and (exc.response.status_code == 429 or exc.response.status_code >= 500)
            )
            schema_error = isinstance(exc, (KeyError, ValueError, TypeError))
            if attempt >= attempts - 1 or not (retryable_http or schema_error):
                raise ProviderError("PROVIDER_OR_SCHEMA_ERROR") from None
            await asyncio.sleep(settings.llm_retry_base_seconds * (2**attempt))
    raise ProviderError("SCHEMA_INVALID")


async def candidate_text(
    prompt: str,
    data: str,
    *,
    role: ModelRole,
    explicit_model: str | None = None,
    protocol: Protocol | None = None,
    max_tokens: int = 1200,
) -> ProviderResult:
    """Return a non-authoritative candidate; callers must apply evidence/rule gates."""

    try:
        prompt_profile = "candidate_analysis.v1"
        return await _call(
            prompt=(
                compile_prompt_rules(prompt_profile) + "\nReturn a candidate analysis only. "
                "Never decide refunds, warranty, liability, authorization, "
                "or another business outcome. " + prompt
            ),
            parts=[{"type": "text", "text": data}],
            role=role,
            required="text",
            max_tokens=max_tokens,
            structured_output=False,
            explicit_model=explicit_model,
            explicit_protocol=protocol,
            candidate_only=True,
        )
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise ProviderError("PROVIDER_ERROR") from exc


async def plain_text(
    prompt: str,
    data: str,
    *,
    role: ModelRole = "translate",
    max_tokens: int = 1200,
    timeout: float | None = None,
) -> ProviderResult:
    """Run a bounded free-text call for response localization."""

    try:
        return await _call(
            prompt=prompt,
            parts=[{"type": "text", "text": data}],
            role=role,
            required="text",
            max_tokens=max_tokens,
            structured_output=False,
            timeout=timeout,
        )
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise ProviderError("PROVIDER_ERROR") from exc
