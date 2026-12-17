"""Optional Langfuse observations with local-safe redaction."""

from collections.abc import Mapping
from typing import Any


SENSITIVE_KEYS = {"authorization", "api_key", "token", "order_ref", "address", "sn"}


def redact(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): "[REDACTED]" if str(key).casefold() in SENSITIVE_KEYS else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value[:20]]
    if isinstance(value, str) and len(value) > 2000:
        return value[:2000] + "…"
    return value


def emit_observation(*, name: str, as_type: str, input_data: Any = None, output: Any = None, metadata: dict | None = None) -> None:
    try:
        from app.config import get_settings

        settings = get_settings()
        if not settings.langfuse_enabled or not settings.langfuse_public_key or not settings.langfuse_secret_key:
            return
        from langfuse import get_client

        client = get_client()
        with client.start_as_current_observation(
            name=name,
            as_type=as_type,
            input=redact(input_data),
            metadata=redact(metadata or {}),
        ) as observation:
            if output is not None:
                observation.update(output=redact(output))
    except Exception:
        # Observability must never fail the business flow.
        return
