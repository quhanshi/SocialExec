"""Static prompt and skill assembly for agents.

Never loads offline statistics, never selects strategy by scenario name, and
never reads hidden triggers or judge fields.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable, Mapping, Sequence

from socialrsi.archive import repo_path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_UNIVERSAL_SKILL_PATH = repo_path(ROOT, "phase10") / "SKILL_UNIVERSAL.md"


def load_skill_text(path: Path | None = None) -> str:
    target = path or DEFAULT_UNIVERSAL_SKILL_PATH
    return target.read_text(encoding="utf-8-sig").strip()


def skill_fingerprint(path: Path | None = None, *, root: Path = ROOT) -> dict[str, str]:
    target = path or DEFAULT_UNIVERSAL_SKILL_PATH
    raw = target.read_bytes()
    rel = target.relative_to(root).as_posix() if target.is_relative_to(root) else str(target)
    return {"path": rel, "sha256": hashlib.sha256(raw).hexdigest()}


def uses_skill(
    arm: str,
    *,
    arm_modes: Mapping[str, str],
    no_skill_arms: Sequence[str],
) -> bool:
    """Return whether static SKILL guidance is attached for a given experimental arm."""
    return arm == "skill" or (arm_modes[arm] != "none" and arm not in no_skill_arms)


def assemble_workspace_addendum(
    arm: str,
    skill: str,
    *,
    environment: str = "sandbox",
    arm_modes: Mapping[str, str],
    no_skill_arms: Sequence[str],
    interface_note_fn: Callable[[str], str],
) -> str:
    """Assemble static SKILL + optional workspace interface note for a condition.

    Chat tool instructions are injected only on live turns (never on final answer
    prompts), preserving exact historical separation between sandbox and chat.
    """
    note = interface_note_fn(arm_modes[arm]) if environment == "sandbox" else ""
    parts = (skill if uses_skill(arm, arm_modes=arm_modes, no_skill_arms=no_skill_arms) else "", note)
    return "\n\n".join(part for part in parts if part)
