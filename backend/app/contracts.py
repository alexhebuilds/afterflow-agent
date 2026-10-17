from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Credentials(Input):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=10, max_length=128)
    name: str = Field(default="", max_length=80)

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        return value.lower()


class VoiceAcousticContext(Input):
    schema_version: Literal["voice-acoustic.v1"]
    quality: Literal["good", "limited", "unavailable"]
    source: Literal["server_audio_aggregate"]
    duration_ms: int | None = Field(default=None, ge=0, le=120_000)
    mean_rms_bps: int | None = Field(default=None, ge=0, le=10_000)
    peak_bps: int | None = Field(default=None, ge=0, le=10_000)
    silence_ratio_bps: int | None = Field(default=None, ge=0, le=10_000)
    speech_rate_cps_bps: int | None = Field(default=None, ge=0, le=50_000)
    pitch_median_hz: float | None = Field(default=None, ge=40, le=600)
    pitch_variation_bps: int | None = Field(default=None, ge=0, le=20_000)
    arousal_bps: int | None = Field(default=None, ge=0, le=10_000)
    decision_eligible: Literal[False] = False


class NewService(Input):
    content: str = Field(min_length=2, max_length=8000)
    product_id: str | None = Field(default=None, min_length=1, max_length=160)
    defer_analysis: bool = False
    voice_context: VoiceAcousticContext | None = None


class Send(Input):
    content: str = Field(min_length=1, max_length=8000)
    expected_version: int = Field(ge=1)
    use_images: bool = False
    attachment_refs: list[str] = Field(default_factory=list, max_length=8)
    voice_context: VoiceAcousticContext | None = None

    @field_validator("attachment_refs")
    @classmethod
    def unique_attachment_refs(cls, value: list[str]) -> list[str]:
        if any(not item or len(item) > 36 for item in value) or len(set(value)) != len(value):
            raise ValueError("attachment_refs must contain unique attachment ids")
        return value


class StartAnalysis(Input):
    expected_version: int = Field(ge=1)
    message_id: str = Field(min_length=1, max_length=36)
    attachment_refs: list[str] = Field(default_factory=list, max_length=8)
    use_images: bool = True

    @field_validator("attachment_refs")
    @classmethod
    def unique_attachment_refs(cls, value: list[str]) -> list[str]:
        if any(not item or len(item) > 36 for item in value) or len(set(value)) != len(value):
            raise ValueError("attachment_refs must contain unique attachment ids")
        return value


class StagedAttachment(Input):
    token: str = Field(min_length=40, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class SpeechRenderView(BaseModel):
    media_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    url: str
    status: Literal["ready"]
    source: Literal["api_tts"]
    format: Literal["wav"]
    cached: bool
    text: str = Field(min_length=1, max_length=1000)
    segment_index: int = Field(ge=0)
    segment_count: int = Field(ge=1)


class TranscriptionView(BaseModel):
    draft_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    text: str = Field(min_length=1, max_length=8000)
    status: Literal["ready"]
    voice_acoustic: VoiceAcousticContext


class ContentImageInput(Input):
    prompt: str = Field(min_length=5, max_length=2000)
    purpose: Literal["help_document", "demo_asset", "promotional_visual"]
    size: Literal["1K", "2K"] = "2K"
    input_image: str | None = Field(default=None, max_length=14_000_000)


class ContentImageView(BaseModel):
    content_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    url: str
    mime: Literal["image/jpeg", "image/png", "image/webp"]
    purpose: Literal["help_document", "demo_asset", "promotional_visual"]
    classification: Literal["non_evidence"]
    evidence_eligible: Literal[False]
    decision_eligible: Literal[False]
    model: str


class Action(Input):
    action: Literal[
        "handoff",
        "cancel_handoff",
        "takeover",
        "renew",
        "release",
        "transfer",
        "note",
        "summary",
        "close",
        "reopen",
        "confirm",
        "cancel_task",
        "resolve_task",
        "rate",
    ]
    expected_version: int = Field(ge=1)
    text: str = Field(default="", max_length=8000)
    task_id: str = Field(default="", max_length=36)
    target: str = Field(default="", max_length=36)
    rating: int | None = Field(default=None, ge=1, le=5)
    summary: dict[Literal["facts", "tried", "promises"], str] | None = None


class InternalDraftInput(Input):
    expected_version: int = Field(ge=1)
    expected_work_item_version: int = Field(ge=1)
    content: str = Field(min_length=2, max_length=8000)


class InternalDraftSend(Input):
    expected_version: int = Field(ge=1)
    expected_work_item_version: int = Field(ge=1)
    expected_draft_version: int = Field(ge=1)


class WorkItemAction(Input):
    expected_version: int = Field(ge=1)
    expected_work_item_version: int = Field(ge=1)
    action_id: str = Field(min_length=3, max_length=120)


class WorkItemResolution(Input):
    expected_version: int = Field(ge=1)
    expected_work_item_version: int = Field(ge=1)
    resolution_code: Literal[
        "resolved_guidance",
        "resolved_business",
        "referred_external",
        "unable_to_resolve",
        "duplicate_request",
    ]
    resolution_summary: str = Field(min_length=5, max_length=4000)
    evidence_refs: list[str] = Field(min_length=1, max_length=40)
    resolved_task_ids: list[str] = Field(default_factory=list, max_length=50)


class Proposal(Input):
    expected_version: int = Field(ge=1)
    kind: Literal["troubleshoot", "repair", "exchange", "return", "warranty", "dealer"]
    title: str = Field(min_length=2, max_length=120)
    detail: str = Field(min_length=5, max_length=4000)


class KnowledgeInput(Input):
    title: str = Field(min_length=2, max_length=160)
    answer: str = Field(min_length=10, max_length=12000)
    conditions: str = Field(min_length=2, max_length=2000)
    source_ids: list[str] = Field(min_length=1, max_length=10)


class KnowledgeAction(Input):
    action: Literal["submit", "review", "evaluate", "check", "publish", "reject", "rollback"]
    expected_version: int
    reason: str = Field(min_length=2, max_length=2000)
    rights_confirmed: bool = False
    redaction_confirmed: bool = False


class PreferenceInput(Input):
    key: Literal["language", "region", "recent_product"]
    value: dict = Field(max_length=10)
    consent: bool


class PreferenceView(BaseModel):
    key: str
    value: dict
    version: int
    consent_at: str
    expires_at: str
    revoked: bool
