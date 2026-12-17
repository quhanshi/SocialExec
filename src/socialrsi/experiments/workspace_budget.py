"""Shared output limit for workspace studies, read once at process startup."""
from pathlib import Path

import yaml

from socialrsi.experiments.resources import ROOT


def load_output_limit(path: Path) -> int:
    config = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    limit = config.get("max_tokens_per_call") if isinstance(config, dict) else None
    if type(limit) is not int or limit <= 0:
        raise ValueError(f"{path}: max_tokens_per_call must be a positive integer")
    return limit


MAX_TOKENS_PER_CALL = load_output_limit(ROOT / "configs" / "workspace.yaml")
