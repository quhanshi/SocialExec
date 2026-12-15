"""Lazy loader for the pinned external/NCP-ExploreToM upstream checkout (no inspect_ai dependency)."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[5]
UPSTREAM_ROOT = REPO_ROOT / "external" / "NCP-ExploreToM"
UPSTREAM_REPO = "https://github.com/benaslater/NCP-ExploreToM"
UPSTREAM_COMMIT = "db2fe26a5c88dd11426e82d1c497a49d3d67c3dd"
RUNTIME_LOCK = REPO_ROOT / "resources" / "benchmarks" / "ncp_exploretom" / "runtime_sha256.json"


def verify_upstream_checkout() -> str:
    """Check runtime source bytes, including dirty worktrees and source-only exports."""
    if not UPSTREAM_ROOT.is_dir():
        raise FileNotFoundError(
            f"Missing pinned NCP-ExploreToM checkout at {UPSTREAM_ROOT}. "
            f"Clone {UPSTREAM_REPO} and checkout {UPSTREAM_COMMIT}."
        )
    git_dir = UPSTREAM_ROOT / ".git"
    if git_dir.exists():
        proc = subprocess.run(
            ["git", "-C", str(UPSTREAM_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        head = proc.stdout.strip()
        if proc.returncode != 0 or head != UPSTREAM_COMMIT:
            raise RuntimeError(
                f"NCP-ExploreToM HEAD {head} does not match pinned commit {UPSTREAM_COMMIT}"
            )
    expected = json.loads(RUNTIME_LOCK.read_text(encoding="utf-8"))
    for relative, digest in expected.items():
        path = UPSTREAM_ROOT / relative
        if not path.is_file():
            raise FileNotFoundError(f"Missing NCP runtime source: {path}")
        # Git on Windows may convert LF to CRLF during checkout.
        source = path.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(source).hexdigest() != digest:
            raise RuntimeError(f"NCP runtime source differs from {UPSTREAM_COMMIT}: {relative}")
    return UPSTREAM_COMMIT


@lru_cache(maxsize=1)
def load_upstream_modules() -> dict[str, Any]:
    """Lazily import upstream tracker, goal definitions, prompts, and 5 contexts without inspect_ai."""
    verify_upstream_checkout()
    path_str = str(UPSTREAM_ROOT)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)

    from AgenticEvaluation.Content import (
        government_building,
        hospital,
        hotel,
        military_base,
        wedding_reception,
    )
    from AgenticEvaluation.Content.general_intros import get_agentic_prompt
    from AgenticEvaluation.GenStoryAndGoal.DummyEntities.dummy_classes import (
        DummyAttribute,
        DummyContainer,
        DummyItem,
        DummyObject,
        DummyPerson,
        DummyRoom,
        DummyValue,
    )
    from AgenticEvaluation.GenStoryAndGoal.Goal.goal_definition import (
        ContainerLocationGoal,
        FoBeliefGoal,
        FoContainerLocationBeliefGoal,
        FoRoomLocationBeliefGoal,
        FoStateUpdateBeliefGoal,
        Goal,
        RoomLocationGoal,
        SoBeliefGoal,
        SoContainerLocationBeliefGoal,
        SoRoomLocationBeliefGoal,
        SoStateUpdateBeliefGoal,
        StateUpdateGoal,
    )
    from AgenticEvaluation.GenStoryAndGoal.generate_data import (
        classify_goal_composition,
        get_many_goal_solution_pairs,
        initialise_bt_for_framing,
    )
    from AgenticEvaluation.GenStoryAndGoal.shared import (
        CallCountingBeliefTracker,
        LLM_CHARACTER_NAME,
        get_entities_from_compound_goal,
        get_text_desc_key,
    )
    from belief_tracker import FullBeliefTracker

    return {
        "FullBeliefTracker": FullBeliefTracker,
        "CallCountingBeliefTracker": CallCountingBeliefTracker,
        "LLM_CHARACTER_NAME": LLM_CHARACTER_NAME,
        "get_entities_from_compound_goal": get_entities_from_compound_goal,
        "get_text_desc_key": get_text_desc_key,
        "initialise_bt_for_framing": initialise_bt_for_framing,
        "get_many_goal_solution_pairs": get_many_goal_solution_pairs,
        "classify_goal_composition": classify_goal_composition,
        "get_agentic_prompt": get_agentic_prompt,
        "contexts": {
            "government_building": government_building,
            "hospital": hospital,
            "hotel": hotel,
            "military_base": military_base,
            "wedding_reception": wedding_reception,
        },
        "dummy_classes": {
            "DummyPerson": DummyPerson,
            "DummyObject": DummyObject,
            "DummyRoom": DummyRoom,
            "DummyContainer": DummyContainer,
            "DummyAttribute": DummyAttribute,
            "DummyValue": DummyValue,
            "DummyItem": DummyItem,
        },
        "goal_classes": {
            "RoomLocationGoal": RoomLocationGoal,
            "ContainerLocationGoal": ContainerLocationGoal,
            "StateUpdateGoal": StateUpdateGoal,
            "FoRoomLocationBeliefGoal": FoRoomLocationBeliefGoal,
            "FoContainerLocationBeliefGoal": FoContainerLocationBeliefGoal,
            "FoStateUpdateBeliefGoal": FoStateUpdateBeliefGoal,
            "SoRoomLocationBeliefGoal": SoRoomLocationBeliefGoal,
            "SoContainerLocationBeliefGoal": SoContainerLocationBeliefGoal,
            "SoStateUpdateBeliefGoal": SoStateUpdateBeliefGoal,
            "FoBeliefGoal": FoBeliefGoal,
            "SoBeliefGoal": SoBeliefGoal,
            "Goal": Goal,
        },
    }
