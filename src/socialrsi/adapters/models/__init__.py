"""Model configuration, response normalization, and client compatibility adapters."""
from __future__ import annotations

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


def __getattr__(name: str):
    """Keep the shared model settings independent of legacy client dependencies."""
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from socialrsi.adapters.models import clients

    value = getattr(clients, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
