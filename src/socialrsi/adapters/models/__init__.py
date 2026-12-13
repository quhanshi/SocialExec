"""Model configuration, response normalization, and client compatibility adapters."""
from __future__ import annotations

from socialrsi.adapters.models.clients import (
    GatewayStirrupClient,
    LLMCallResult,
    LLMClient,
    Phase9LLMClient,
    parse_first_tool_call,
    sanitize_headers,
)
from socialrsi.adapters.models.config import (
    ModelCredentials,
    ModelRoleSpec,
    configure_workspace_env,
    load_credentials,
    load_gateway_credentials,
    resolve_role_credentials,
)
from socialrsi.adapters.models.sanitization import (
    sanitize_ci_response,
    sanitize_dsml_text,
    sanitize_model_response,
    sanitize_tool_args,
    validate_tool_arguments,
)

__all__ = [
    "GatewayStirrupClient",
    "LLMCallResult",
    "LLMClient",
    "ModelCredentials",
    "ModelRoleSpec",
    "Phase9LLMClient",
    "configure_workspace_env",
    "load_credentials",
    "load_gateway_credentials",
    "parse_first_tool_call",
    "resolve_role_credentials",
    "sanitize_ci_response",
    "sanitize_dsml_text",
    "sanitize_headers",
    "sanitize_model_response",
    "sanitize_tool_args",
    "validate_tool_arguments",
]
