"""Workspace-isolated environment configuration and credential loading."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ModelCredentials:
    """Runtime model API credentials loaded from env vars or llm.txt."""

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
    """Load base URL, API key, and model ID from env overrides or llm.txt.

    Expected non-empty lines in llm.txt:
      line 1: base URL
      line 2: API key
      line 3: model ID
    """
    ws_root = Path(root).resolve() if root is not None else DEFAULT_WORKSPACE_ROOT
    env_base = os.environ.get("SOCIALRSI_BASE_URL", "").strip()
    env_key = os.environ.get("SOCIALRSI_API_KEY", "").strip()
    env_model = os.environ.get("SOCIALRSI_MODEL", "").strip()

    file_base = ""
    file_key = ""
    file_model = ""
    llm_path = ws_root / "llm.txt"
    if llm_path.exists():
        lines = [
            line.strip()
            for line in llm_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(lines) >= 1:
            file_base = lines[0]
        if len(lines) >= 2:
            file_key = lines[1]
        if len(lines) >= 3:
            file_model = lines[2]

    base_url = env_base or file_base
    api_key = env_key or file_key
    model = env_model or file_model

    if not base_url or not api_key or not model:
        raise ValueError(
            "Missing model credentials: ensure llm.txt or SOCIALRSI_* env vars provide base_url, api_key, and model."
        )

    if normalize_v1:
        base_url = _normalize_openai_base_url(base_url)

    return ModelCredentials(base_url=base_url, api_key=api_key, model=model)
