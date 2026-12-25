"""Model configuration, credential resolution, and role routing."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from socialrsi.env import (
    DEEPSEEK_FLASH,
    DEFAULT_WORKSPACE_ROOT,
    FLASH_1214,
    ModelCredentials,
    configure_workspace_env,
    load_credentials,
    load_gateway_credentials,
    wire_model,
)


DEFAULT_MODEL = DEEPSEEK_FLASH
LEGACY_FLASH = "deepseek-v4.1-flash-1017"
CI_MODELS = (DEFAULT_MODEL, FLASH_1214, LEGACY_FLASH, "qwen4-max")


@dataclass(frozen=True)
class ModelRoleSpec:
    """Explicit separation between logical role alias, actual model ID, and thinking effort."""

    alias: str
    actual_model: str
    reasoning_effort: str | None = None
    api_key_env: str = "SOCIALRSI_API_KEY"
    extra: dict[str, Any] = field(default_factory=dict)

    def to_compat_route(self, creds: ModelCredentials) -> dict[str, Any]:
        extra = dict(self.extra)
        if self.reasoning_effort and "reasoning_effort" not in extra:
            extra["reasoning_effort"] = self.reasoning_effort
        return {
            "base_url": creds.base_url,
            "api_key_env": self.api_key_env,
            "model": wire_model(creds.base_url, self.actual_model),
            "extra": extra,
        }


def resolve_role_credentials(
    model_id: str,
    root: Path | str | None = None,
) -> tuple[ModelCredentials, ModelCredentials]:
    """Return (default_credentials, model_specific_or_default_credentials) from llm.toml."""
    default, profiles = load_gateway_credentials(root)
    return default, profiles.get(model_id, default)


__all__ = [
    "DEFAULT_WORKSPACE_ROOT",
    "ModelCredentials",
    "ModelRoleSpec",
    "configure_workspace_env",
    "load_credentials",
    "load_gateway_credentials",
    "resolve_role_credentials",
]
