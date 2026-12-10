"""Workspace-isolated environment configuration and credential loading."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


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
    """Normalize base URL to include /v1 unless already present."""
    clean = url.strip().rstrip("/")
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
    """Load credentials from llm.toml with per-field SOCIALRSI_* overrides."""
    ws_root = Path(root).resolve() if root is not None else DEFAULT_WORKSPACE_ROOT
    path = ws_root / "llm.toml"
    if not path.exists():
        config = {}
    else:
        try:
            # Windows PowerShell may write a UTF-8 byte-order mark.
            config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except (tomllib.TOMLDecodeError, UnicodeError):
            # Parser diagnostics can contain pieces of the source.
            raise ValueError("Invalid llm.toml. Use UTF-8 TOML syntax with quoted string values.") from None

    fields = {
        "base_url": "SOCIALRSI_BASE_URL",
        "api_key": "SOCIALRSI_API_KEY",
        "model": "SOCIALRSI_MODEL",
    }
    if "llm" in config:
        if not isinstance(config["llm"], dict) or any(key in config for key in fields):
            raise ValueError("In llm.toml, set credential fields either at the top level or in [llm], not both.")
        config = config["llm"]

    values = {}
    for key, env_name in fields.items():
        value = os.environ.get(env_name, "").strip() or config.get(key, "")
        if not isinstance(value, str):
            raise ValueError(f"llm.toml field {key!r} must be a quoted string.")
        values[key] = value.strip()

    missing = [key for key, value in values.items() if not value]
    if missing:
        raise ValueError(f"Missing model credentials: {', '.join(missing)}. Set them in llm.toml or SOCIALRSI_* environment variables.")

    base_url = values["base_url"]
    if normalize_v1:
        base_url = _normalize_openai_base_url(base_url)
    return ModelCredentials(base_url=base_url, api_key=values["api_key"], model=values["model"])
