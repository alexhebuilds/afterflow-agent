from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "TraceWeave Support"
    app_env: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    database_url: str = "postgresql+psycopg:///traceweave"
    upload_dir: str = "var/uploads"
    media_cache_dir: str = "var/media"
    knowledge_dir: str = "var/knowledge"
    competition_data_dir: str = "var/competition/normalized"
    vector_store_dir: str = "var/vector_store"
    embedding_model_path: str = "app/models/bge-m3"
    embedding_device: str = "cuda"
    embedding_batch_size: int = 16
    visual_embedding_enabled: bool = True
    visual_embedding_model: str = "facebook/dinov2-small"
    visual_embedding_device: str = "cuda"
    visual_embedding_batch_size: int = Field(default=32, ge=1, le=128)
    visual_embedding_local_files_only: bool = True
    visual_embedding_cache_dir: str = "var/visual_catalog"
    catalog_path: str = "data/reference/eufy_service/s1_pro.json"
    product_catalog_path: str = "data/reference/eufy_service/full_catalog/product_profiles.json"
    product_resource_path: str = "data/reference/eufy_service/full_catalog/resources.json"
    product_asset_root: str = "data/reference/eufy_service/full_catalog"
    official_knowledge_dir: str = "data/reference/eufy_service/full_catalog"
    understanding_rules_path: str = "config/understanding_rules.json"
    skills_dir: str = "skills"
    competition_sop_manifest_path: str = "config/competition_sops.json"
    part_manifest_path: str = "config/part_manifests.json"
    worker_enabled: bool = True
    worker_poll_interval_seconds: float = Field(default=0.25, ge=0.05, le=5)
    event_poll_interval_seconds: float = Field(default=0.5, ge=0.1, le=10)
    cookie_secure: bool = False
    session_days: int = 14
    llm_base_url: str = "https://ai-router-cn-pub.anker-in.com"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_protocol: Literal["openai", "anthropic"] = "openai"
    llm_primary_model: str = ""
    llm_primary_protocol: Literal["openai", "anthropic"] | None = None
    llm_review_model: str = ""
    llm_review_protocol: Literal["openai", "anthropic"] | None = None
    llm_classify_model: str = ""
    mcp_server_url: str = ""
    mcp_server_token: str = ""
    mcp_tool_ids: str = ""
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    llm_classify_protocol: Literal["openai", "anthropic"] | None = None
    llm_long_context_model: str = ""
    llm_long_context_protocol: Literal["openai", "anthropic"] | None = None
    llm_vision_model: str = ""
    llm_vision_protocol: Literal["openai", "anthropic"] | None = None
    llm_video_model: str = ""
    llm_video_protocol: Literal["openai", "anthropic"] | None = None
    llm_vision: bool = False
    llm_timeout: float = Field(default=45, gt=0, le=300)
    llm_max_attempts: int = Field(default=3, ge=1, le=5)
    llm_retry_base_seconds: float = Field(default=0.2, ge=0, le=10)
    # Understanding is latency-sensitive and has a deterministic fallback. Keep it
    # on a fast multimodal model with one bounded attempt instead of inheriting the
    # slower retry policy used by planning and answer generation.
    llm_understand_model: str = "hackathon/v_model/nova-pro"
    llm_understand_timeout: float = Field(default=12, gt=0, le=120)
    llm_understand_max_attempts: int = Field(default=1, ge=1, le=2)
    llm_understand_max_tokens: int = Field(default=1800, ge=256, le=4096)
    # Material/OCR intake (invoice, receipt, order documents) is a document-heavy
    # vision task. nova-pro intermittently truncates tabular invoice transcripts
    # mid-JSON on this router; kimi-k3 stays schema-valid at similar or better
    # latency, so the material profile gets its own model and timeout budget.
    llm_material_model: str = "hackathon/v_model/kimi-k3"
    llm_material_timeout: float = Field(default=45, gt=0, le=120)
    llm_material_max_attempts: int = Field(default=2, ge=1, le=3)
    # Product identification uses a separate non-thinking vision model so the
    # interactive picker stays fast (qwen-max on this router always reasons and
    # burns the whole completion budget before emitting any content).
    llm_identify_model: str = "hackathon/v_model/nova-pro"
    llm_identify_timeout: float = Field(default=12, gt=0, le=120)
    # Material/OCR intake (invoice, receipt, order documents) is a document-heavy
    # vision task. nova-pro intermittently truncates tabular invoice transcripts
    # mid-JSON on this router; kimi-k3 stays schema-valid at similar or better
    # latency, so the material profile gets its own model and timeout budget.
    llm_material_model: str = "hackathon/v_model/kimi-k3"
    llm_material_timeout: float = Field(default=45, gt=0, le=120)
    llm_material_max_attempts: int = Field(default=2, ge=1, le=3)
    # Non-Chinese/English replies use a small, bounded localization call only after
    # the grounded response has been selected.
    llm_translate_model: str = "hackathon/v_model/deepseek-v4.1-flash"
    llm_translate_protocol: Literal["openai", "anthropic"] | None = None
    llm_translate_timeout: float = Field(default=12, gt=0, le=120)
    llm_translate_max_attempts: int = Field(default=2, ge=1, le=3)
    tts_enabled: bool = False
    tts_api_url: str = (
        "https://ai-router-cn-pub.anker-in.com/"
        "openai_passthrough/services/audio/tts/SpeechSynthesizer"
    )
    tts_api_key: str = ""
    tts_model: str = "hackathon/v_model/qwen-audio-3.0-tts-flash"
    tts_provider: str = "dashscope_audio"
    tts_voice: str = ""
    tts_rate: float = Field(default=0.92, ge=0.5, le=2.0)
    tts_pitch: float = Field(default=1.0, ge=0.5, le=2.0)
    tts_volume: int = Field(default=75, ge=0, le=100)
    tts_instruction: str = Field(default="", max_length=500)
    tts_timeout: float = Field(default=30, gt=0, le=120)
    tts_cache_dir: str = "var/speech"
    tts_max_characters: int = Field(default=4000, ge=100, le=10000)
    tts_segment_characters: int = Field(default=90, ge=20, le=300)
    asr_enabled: bool = False
    asr_api_url: str = (
        "https://ai-router-cn-pub.anker-in.com/"
        "openai_passthrough/services/aigc/multimodal-generation/generate"
    )
    asr_api_key: str = ""
    asr_model: str = "hackathon/v_model/qwen-audio-3.0-asr-flash"
    asr_provider: str = "dashscope_audio"
    asr_timeout: float = Field(default=30, gt=0, le=120)
    video_direct_enabled: bool = False
    video_understanding_mode: Literal["frames", "direct", "hybrid"] = "frames"
    video_audio_asr_enabled: bool = False
    image_generation_enabled: bool = False
    image_generation_api_url: str = "https://ai-router-cn-pub.anker-in.com/v1/images/generations"
    image_generation_api_key: str = ""
    image_generation_model: str = "hackathon/v_model/doubao-seedream-5-0-pro"
    image_generation_timeout: float = Field(default=120, gt=0, le=300)
    generated_content_dir: str = "var/generated-content"
    order_integration_mode: Literal["sandbox", "external", "disabled"] = "sandbox"
    order_api_base_url: str = ""
    order_api_token: str = ""
    case_api_base_url: str = ""
    case_api_token: str = ""
    case_webhook_secret: str = ""
    case_webhook_tolerance_seconds: int = Field(default=300, ge=30, le=3600)
    case_reconcile_max_attempts: int = Field(default=5, ge=1, le=20)
    case_integration_mode: Literal["assisted", "sandbox"] = "sandbox"
    case_sandbox_manifest_version: str = "competition-case-sandbox.v1"
    tool_timeout: float = Field(default=10, gt=0, le=300)
    tool_max_attempts: int = Field(default=3, ge=1, le=10)
    tool_retry_base_seconds: float = Field(default=0.1, ge=0, le=10)
    tool_circuit_failure_threshold: int = Field(default=5, ge=1, le=100)
    tool_circuit_window_seconds: int = Field(default=60, ge=1, le=3600)
    handoff_first_response_minutes: int = Field(default=15, ge=1, le=1440)
    handoff_resolution_minutes: int = Field(default=240, ge=5, le=10080)
    gate_informational_threshold_bps: int = Field(default=7000, ge=0, le=10000)
    gate_guidance_threshold_bps: int = Field(default=8500, ge=0, le=10000)
    gate_transactional_threshold_bps: int = Field(default=9000, ge=0, le=10000)
    gate_calibration_version: str = "evidence-reliability.v1"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_gate_thresholds(self):
        if not (
            self.gate_informational_threshold_bps
            <= self.gate_guidance_threshold_bps
            <= self.gate_transactional_threshold_bps
        ):
            raise ValueError("gate thresholds must increase with business risk")
        return self

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def effective_tts_api_key(self) -> str:
        if self.tts_provider in {"dashscope", "dashscope_ws"}:
            return self.tts_api_key
        return self.tts_api_key or self.llm_api_key

    @property
    def effective_asr_api_key(self) -> str:
        if self.asr_provider == "dashscope_realtime":
            return self.asr_api_key
        return self.asr_api_key or self.llm_api_key

    @property
    def effective_image_generation_api_key(self) -> str:
        return self.image_generation_api_key or self.llm_api_key

    @property
    def tts_configured(self) -> bool:
        return bool(
            self.tts_enabled
            and self.tts_api_url
            and self.effective_tts_api_key
            and self.tts_model
            and self.tts_provider
            and self.tts_voice
        )

    @property
    def asr_configured(self) -> bool:
        return bool(
            self.asr_enabled
            and self.asr_api_url
            and self.effective_asr_api_key
            and self.asr_model
            and self.asr_provider
        )

    @property
    def image_generation_configured(self) -> bool:
        return bool(
            self.image_generation_enabled
            and self.image_generation_api_url
            and self.effective_image_generation_api_key
            and self.image_generation_model
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
