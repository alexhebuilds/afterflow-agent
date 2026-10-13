from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "TraceWeave Support"
    app_env: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    database_url: str = "postgresql+psycopg:///traceweave"
    upload_dir: str = "var/uploads"
    knowledge_dir: str = "var/knowledge"
    competition_data_dir: str = "var/competition/normalized"
    catalog_path: str = "data/reference/eufy_service/s1_pro.json"
    product_catalog_path: str = (
        "data/reference/eufy_service/full_catalog/product_profiles.json"
    )
    product_resource_path: str = (
        "data/reference/eufy_service/full_catalog/resources.json"
    )
    product_asset_root: str = "data/reference/eufy_service/full_catalog"
    cookie_secure: bool = False
    session_days: int = 14
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_vision: bool = False
    llm_timeout: float = 45

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
