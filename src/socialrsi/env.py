"""Workspace-isolated environment configuration and credential loading."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAX_OUTPUT_TOKENS = 32768
DEEPSEEK_BASE = "https://api.deepseek.com"
DEEPSEEK_FLASH = "deepseek-flash"
FLASH_1214 = "deepseek-v4.1-flash-1214"


def is_deepseek(url: str) -> bool:
    """Only the official OpenAI-compatible endpoint may receive the official key."""
    return str(url).strip().rstrip("/") in (DEEPSEEK_BASE, DEEPSEEK_BASE + "/v1")


def wire_model(base_url: str, model: str) -> str:
    # Versioned 1214 plans predate the direct route. Do not remap any other model.
    return DEEPSEEK_FLASH if is_deepseek(base_url) and model == FLASH_1214 else model


@dataclass(frozen=True)
class ModelCredentials:
    """Runtime model API credentials loaded from env vars or llm.toml."""

    base_url: str
    api_key: str
    model: str

    def masked_summary(self) -> dict[str, str]:
        """Return a safe dictionary representation without exposing the secret key."""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "api_key_present": str(bool(self.api_key)),
            "api_key_len": str(len(self.api_key)),
        }


def configure_workspace_env(root: Path | str | None = None) -> Path:
    """Configure local cache and temp directories strictly inside the workspace."""
    ws_root = Path(root).resolve() if root is not None else DEFAULT_WORKSPACE_ROOT
    cache_root = ws_root / ".cache"

    dirs = {
        "UV_CACHE_DIR": cache_root / "uv",
        "UV_PYTHON_INSTALL_DIR": cache_root / "uv-python",
        "HF_HOME": cache_root / "hf",
        "HF_DATASETS_CACHE": cache_root / "hf" / "datasets",
        "XDG_CACHE_HOME": cache_root / "xdg",
        "TORCH_HOME": cache_root / "torch",
        "TMP": cache_root / "tmp",
        "TEMP": cache_root / "tmp",
        "MPLCONFIGDIR": cache_root / "mpl",
    }
    for env_name, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        os.environ[env_name] = str(path)

    return ws_root


def _normalize_openai_base_url(url: str) -> str:
    """Keep DeepSeek's native root and normalize other OpenAI-style gateways."""
    clean = url.strip().rstrip("/")
    if is_deepseek(clean):
        return DEEPSEEK_BASE
    if not clean:
        return clean
    if clean.endswith("/v1"):
        return clean
    return f"{clean}/v1"


def load_credentials(
    root: Path | str | None = None,
    *,
    normalize_v1: bool = True,
) -> ModelCredentials:
    """Load [default] for callers not selecting a model-specific route."""
    default, _ = load_gateway_credentials(root, normalize_v1=normalize_v1)
    return default


def _read_llm_config(root: Path | str | None) -> dict:
    ws_root = Path(root).resolve() if root is not None else DEFAULT_WORKSPACE_ROOT
    path = ws_root / "llm.toml"
    if not path.exists():
        return {}
    try:
        # Windows PowerShell may write a UTF-8 byte-order mark.
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeError):
        # Parser diagnostics can contain pieces of the source.
        raise ValueError("Invalid llm.toml. Use UTF-8 TOML syntax with quoted string values.") from None


def load_max_output_tokens(root: Path | str | None = None) -> int:
    """Read the shared per-request output limit without requiring credentials."""
    config = _read_llm_config(root)
    table = config.get("default", {})
    if not isinstance(table, dict) or "max_output_tokens" in config:
        raise ValueError("Put max_output_tokens under [default] in llm.toml.")
    value = table.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS)
    if type(value) is not int or value <= 0:
        raise ValueError("llm.toml default.max_output_tokens must be a positive integer.")
    return value


def load_gateway_credentials(
    root: Path | str | None = None,
    *,
    normalize_v1: bool = True,
) -> tuple[ModelCredentials, dict[str, ModelCredentials]]:
    """Load [default] and index [profiles.*] by their exact model IDs."""
    config = _read_llm_config(root)

    fields = {
        "base_url": "SOCIALRSI_BASE_URL",
        "api_key": "SOCIALRSI_API_KEY",
        "model": "SOCIALRSI_MODEL",
    }
    default_table = config.get("default", {})
    if any(key in config for key in (*fields, "llm")) or not isinstance(default_table, dict):
        raise ValueError("Put default credentials under [default] in llm.toml.")
    profile_tables = config.get("profiles", {})
    if not isinstance(profile_tables, dict):
        raise ValueError("Use [profiles.<name>] tables in llm.toml.")

    def string_value(table, key, label, fallback=""):
        value = table.get(key, fallback)
        if not isinstance(value, str):
            raise ValueError(f"llm.toml {label}.{key} must be a quoted string.")
        if key in table and not value.strip():
            raise ValueError(f"llm.toml {label}.{key} must not be empty.")
        return value.strip()

    def credentials(values):
        url = values["base_url"]
        return ModelCredentials(
            base_url=_normalize_openai_base_url(url) if normalize_v1 else url,
            api_key=values["api_key"],
            model=values["model"],
        )

    configured_url = string_value(default_table, "base_url", "default")
    url = os.environ.get("SOCIALRSI_BASE_URL", "").strip() or configured_url
    official = is_deepseek(url)
    model = os.environ.get("SOCIALRSI_MODEL", "").strip() or string_value(default_table, "model", "default")
    if official:
        # A legacy SOCIALRSI_API_KEY may still belong to a different gateway.
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key and is_deepseek(configured_url):
            key = default_table.get("api_key", "")
            if not isinstance(key, str):
                raise ValueError("llm.toml default.api_key must be a quoted string.")
            key = key.strip()
        if not key or key.startswith(("<", "sk-your-")):
            raise ValueError("Set DEEPSEEK_API_KEY or fill [default].api_key in llm.toml.")
        model = wire_model(url, model or DEEPSEEK_FLASH)
    else:
        key = os.environ.get("SOCIALRSI_API_KEY", "").strip()
        if not key and not is_deepseek(configured_url):
            key = string_value(default_table, "api_key", "default")
    values = {"base_url": url, "api_key": key, "model": model}
    missing = [key for key, value in values.items() if not value]
    if missing:
        names = ", ".join(missing)
        raise ValueError(f"Missing model credentials: {names}. Set them in [default] in llm.toml or SOCIALRSI_* environment variables.")

    by_model = {}
    for name, profile in profile_tables.items():
        if not isinstance(profile, dict):
            raise ValueError("Each llm.toml profile must be a [profiles.<name>] table.")
        label = f"profiles.{name}"
        model = string_value(profile, "model", label)
        if not model:
            raise ValueError(f"llm.toml {label}.model is required.")
        if model in by_model:
            raise ValueError("Each llm.toml profile must declare a distinct model ID.")
        profile_url = string_value(profile, "base_url", label, values["base_url"])
        if is_deepseek(profile_url) != official and "api_key" not in profile:
            raise ValueError(f"llm.toml {label} requires its own api_key for a different provider.")
        by_model[model] = credentials({
            "base_url": profile_url,
            "api_key": string_value(profile, "api_key", label, values["api_key"]),
            "model": model,
        })
    return credentials(values), by_model
