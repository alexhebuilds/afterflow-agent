"""The organizer gateway's bounded model catalog and role routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.config import Settings

Protocol = Literal["openai", "anthropic"]
ModelRole = Literal[
    "primary",
    "review",
    "classify",
    "long_context",
    "vision",
    "video",
    "translate",
]
Capability = Literal["text", "vision", "video", "audio_in", "audio_out", "image_out"]


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    protocols: frozenset[Protocol]
    capabilities: frozenset[Capability]
    context_tokens: int | None
    max_output_tokens: int | None
    anthropic_model_id: str | None = None

    def request_model_id(self, protocol: Protocol) -> str:
        if protocol not in self.protocols:
            raise ValueError(f"MODEL_PROTOCOL_UNSUPPORTED:{self.model_id}:{protocol}")
        if protocol == "anthropic":
            if not self.anthropic_model_id:
                raise ValueError(f"MODEL_PROTOCOL_UNSUPPORTED:{self.model_id}:{protocol}")
            return self.anthropic_model_id
        return self.model_id


MODELS: dict[str, ModelSpec] = {
    spec.model_id: spec
    for spec in (
        ModelSpec(
            "hackathon/v_model/glm-5.2",
            frozenset({"openai", "anthropic"}),
            frozenset({"text"}),
            1_000_000,
            128_000,
            "hackathon/v_model/anthropic-glm-5.2",
        ),
        ModelSpec(
            "hackathon/v_model/deepseek-v4-pro",
            frozenset({"openai", "anthropic"}),
            frozenset({"text"}),
            1_000_000,
            384_000,
            "hackathon/v_model/anthropic-deepseek-v4-pro",
        ),
        ModelSpec(
            "hackathon/v_model/deepseek-v4.1-flash",
            frozenset({"openai", "anthropic"}),
            frozenset({"text"}),
            1_000_000,
            384_000,
            "hackathon/v_model/anthropic-deepseek-v4-1-flash",
        ),
        ModelSpec(
            "hackathon/v_model/qwen-max",
            frozenset({"openai"}),
            frozenset({"text", "vision", "video"}),
            1_000_000,
            128_000,
        ),
        ModelSpec(
            "hackathon/v_model/kimi-k3",
            frozenset({"openai", "anthropic"}),
            frozenset({"text", "vision", "video"}),
            1_000_000,
            1_000_000,
            "hackathon/v_model/anthropic-kimi-k3",
        ),
        ModelSpec(
            "hackathon/v_model/nova-pro",
            frozenset({"openai", "anthropic"}),
            frozenset({"text", "vision", "video"}),
            300_000,
            10_000,
            "hackathon/v_model/nova-pro",
        ),
        ModelSpec(
            "hackathon/v_model/qwen-audio-3.0-asr-flash",
            frozenset({"openai"}),
            frozenset({"audio_in", "text"}),
            None,
            None,
        ),
        ModelSpec(
            "hackathon/v_model/qwen-audio-3.0-tts-flash",
            frozenset({"openai"}),
            frozenset({"text", "audio_out"}),
            None,
            None,
        ),
        ModelSpec(
            "hackathon/v_model/doubao-seedream-5-0-pro",
            frozenset({"openai"}),
            frozenset({"text", "vision", "image_out"}),
            None,
            None,
        ),
    )
}

ROLE_MODEL_FIELDS: dict[ModelRole, str] = {
    "primary": "llm_primary_model",
    "review": "llm_review_model",
    "classify": "llm_classify_model",
    "long_context": "llm_long_context_model",
    "vision": "llm_vision_model",
    "video": "llm_video_model",
    "translate": "llm_translate_model",
}
ROLE_PROTOCOL_FIELDS: dict[ModelRole, str] = {
    role: f"llm_{role}_protocol" for role in ROLE_MODEL_FIELDS
}


def model_spec(model_id: str, settings: Settings) -> ModelSpec:
    if model_id in MODELS:
        return MODELS[model_id]
    # Compatibility: existing deployments may use another OpenAI-compatible model.
    capabilities: set[Capability] = {"text"}
    if settings.llm_vision:
        capabilities.add("vision")
    return ModelSpec(
        model_id=model_id,
        protocols=frozenset({settings.llm_protocol}),
        capabilities=frozenset(capabilities),
        context_tokens=None,
        max_output_tokens=None,
    )


def model_for_role(
    settings: Settings,
    role: ModelRole,
    *,
    required: Capability = "text",
) -> tuple[ModelSpec, Protocol]:
    configured = str(getattr(settings, ROLE_MODEL_FIELDS[role], "") or "").strip()
    model_id = configured or settings.llm_model
    if not model_id:
        raise ValueError(f"MODEL_ROLE_UNCONFIGURED:{role}")
    spec = model_spec(model_id, settings)
    protocol = getattr(settings, ROLE_PROTOCOL_FIELDS[role], None) or settings.llm_protocol
    if required not in spec.capabilities:
        raise ValueError(f"MODEL_CAPABILITY_UNSUPPORTED:{model_id}:{required}")
    spec.request_model_id(protocol)
    return spec, protocol
