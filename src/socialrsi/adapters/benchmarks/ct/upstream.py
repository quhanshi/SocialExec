"""Pinned upstream loader for Colored Trails (Theory-of-Mind-in-LLMs@21fcdb9)."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from socialrsi.experiments.resources import ROOT

UPSTREAM_ROOT = ROOT / "external" / "Theory-of-Mind-in-LLMs"
UPSTREAM_COMMIT = "21fcdb90aed7d1d2c950c808b07c80eb45d84bc5"
BOARDS_50_PATH = UPSTREAM_ROOT / "boards_50.json"

COLOR_NAMES = ("White", "Black", "Magenta", "Gray", "Yellow")
GOAL_COORDS = (
    (0, 0), (0, 1), (0, 3), (0, 4),
    (1, 0), (1, 4),
    (3, 0), (3, 4),
    (4, 0), (4, 1), (4, 3), (4, 4),
)


def verify_upstream_checkout() -> str:
    if not UPSTREAM_ROOT.is_dir():
        raise FileNotFoundError(f"Missing CT upstream checkout at {UPSTREAM_ROOT}")
    head = subprocess.check_output(
        ["git", "-C", str(UPSTREAM_ROOT), "rev-parse", "HEAD"],
        text=True,
        timeout=10,
    ).strip()
    if head != UPSTREAM_COMMIT:
        raise RuntimeError(f"CT upstream commit mismatch: expected {UPSTREAM_COMMIT}, got {head}")
    return head


@lru_cache(maxsize=1)
def load_upstream_modules() -> dict[str, Any]:
    verify_upstream_checkout()
    root_str = str(UPSTREAM_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    from agents.tom_agent import Agent_ct, Tom0_model_ct
    from game.colored_trails import Game_ct

    return {
        "Game_ct": Game_ct,
        "Agent_ct": Agent_ct,
        "Tom0_model_ct": Tom0_model_ct,
        "commit": UPSTREAM_COMMIT,
    }


def load_boards_50() -> list[dict[str, Any]]:
    verify_upstream_checkout()
    raw = json.loads(BOARDS_50_PATH.read_text(encoding="utf-8"))
    return list(raw["boards"])


def boards_50_sha256() -> str:
    return hashlib.sha256(BOARDS_50_PATH.read_bytes()).hexdigest()
