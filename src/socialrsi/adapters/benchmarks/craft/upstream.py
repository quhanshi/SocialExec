"""Pinned upstream loader for CRAFT@04238f3, decoupled from heavy training deps."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import logging
import subprocess
import sys
import types
from typing import Any

from socialrsi.experiments.resources import ROOT

UPSTREAM_ROOT = ROOT / "external" / "CRAFT"
UPSTREAM_COMMIT = "04238f3cef6ccf125c63ece5fc301adb188d919d"
DATASET_20_PATH = UPSTREAM_ROOT / "data" / "structures_dataset_20.json"


def verify_upstream_checkout() -> str:
    if not UPSTREAM_ROOT.is_dir():
        raise FileNotFoundError(f"Missing CRAFT upstream checkout at {UPSTREAM_ROOT}")
    head = subprocess.check_output(
        ["git", "-C", str(UPSTREAM_ROOT), "rev-parse", "HEAD"],
        text=True,
        timeout=10,
    ).strip()
    if head != UPSTREAM_COMMIT:
        raise RuntimeError(f"CRAFT upstream commit mismatch: expected {UPSTREAM_COMMIT}, got {head}")
    return head


@lru_cache(maxsize=1)
def load_upstream_modules() -> dict[str, Any]:
    verify_upstream_checkout()
    root_str = str(UPSTREAM_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    # Ensure upstream imports of openai/dotenv/transformers never fail or load weights.
    if "dotenv" not in sys.modules:
        stub_dotenv = types.ModuleType("dotenv")
        stub_dotenv.load_dotenv = lambda *a, **kw: False  # type: ignore[attr-defined]
        sys.modules["dotenv"] = stub_dotenv

    import structure_generator_v2 as sg
    from task_progress_tracker import TaskProgressTracker
    from agents.environment import EnhancedGameState, get_oracle_moves
    from agents.oracle import enumerate_correct_actions

    # CRAFT catches print failures inside move validation. A GBK pipe cannot
    # print the span arrow, so valid large blocks disappear from the shortlist.
    # Route just the pinned simulator modules' diagnostics away from stdout.
    for obj in (EnhancedGameState, TaskProgressTracker, enumerate_correct_actions):
        module = sys.modules[obj.__module__]
        module.print = logging.getLogger(f"{__name__}.{module.__name__}").debug

    return {
        "EnhancedGameState": EnhancedGameState,
        "TaskProgressTracker": TaskProgressTracker,
        "get_oracle_moves": get_oracle_moves,
        "enumerate_correct_actions": enumerate_correct_actions,
        "get_director_views": sg.get_director_views,
        "get_block_encoding_reference": sg.get_block_encoding_reference,
        "get_coordinate_system_reference": sg.get_coordinate_system_reference,
        "ALL_COORDS": sg.ALL_COORDS,
        "BLOCK_TYPES": sg.BLOCK_TYPES,
        "COLOR_NAMES": sg.COLOR_NAMES,
        "commit": UPSTREAM_COMMIT,
    }


def load_structures_20() -> list[dict[str, Any]]:
    verify_upstream_checkout()
    data = json.loads(DATASET_20_PATH.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "structures" in data:
        return list(data["structures"])
    return list(data)


def dataset_20_sha256() -> str:
    return hashlib.sha256(DATASET_20_PATH.read_bytes()).hexdigest()
