"""Phase 13 frozen experiment configuration, 2x2 arm definitions, and shared SKILL loader."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Literal

from socialrsi.archive import repo_path

ROOT_DIR = Path(__file__).resolve().parents[3]
SKILL_P12_PATH = repo_path(ROOT_DIR, "phase12") / "SKILL_P12.md"

Phase13Arm = Literal["A_review", "B_notes", "C_exec_turn", "D_exec_persist"]
ALL_PHASE13_ARMS: tuple[Phase13Arm, ...] = (
    "A_review",
    "B_notes",
    "C_exec_turn",
    "D_exec_persist",
)


@dataclass(frozen=True)
class ArmCapabilitySpec:
    arm: Phase13Arm
    can_exec_python: bool
    persist_across_turns: bool
    tool_names: tuple[str, ...]
    interface_note: str


ARM_SPECS: dict[Phase13Arm, ArmCapabilitySpec] = {
    "A_review": ArmCapabilitySpec(
        arm="A_review",
        can_exec_python=False,
        persist_across_turns=False,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (NO CODE EXECUTION, TURN-LOCAL SCRATCH ONLY):\n"
            "- Optional tools available before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`.\n"
            "- Files you write exist ONLY within this single round and are automatically wiped at the end of the round.\n"
            "- No Python or shell code execution tool is enabled in this configuration.\n"
            "- You may also call `submit_message` directly without calling any workspace tool.\n"
            "- In the final answer prompt after chat ends, respond directly without tools."
        ),
    ),
    "B_notes": ArmCapabilitySpec(
        arm="B_notes",
        can_exec_python=False,
        persist_across_turns=True,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (NO CODE EXECUTION, EPISODE-PERSISTENT NOTES):\n"
            "- Optional tools available before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`.\n"
            "- Files you write remain saved in this role's private workspace for the rest of this episode only; use `workspace_list` / `workspace_read` to inspect prior notes.\n"
            "- No Python or shell code execution tool is enabled in this configuration.\n"
            "- You may also call `submit_message` directly without calling any workspace tool.\n"
            "- In the final answer prompt after chat ends, respond directly without tools."
        ),
    ),
    "C_exec_turn": ArmCapabilitySpec(
        arm="C_exec_turn",
        can_exec_python=True,
        persist_across_turns=False,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "run_python", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (ISOLATED PYTHON EXECUTION, TURN-LOCAL SCRATCH ONLY):\n"
            "- Optional tools available before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`, `run_python`.\n"
            "- You may run self-written Python 3 in an offline sandboxed `/work` directory via `run_python`.\n"
            "- Both your workspace files and sandbox state are automatically wiped at the end of each round.\n"
            "- You may also call `submit_message` directly without calling any workspace tool.\n"
            "- In the final answer prompt after chat ends, respond directly without tools."
        ),
    ),
    "D_exec_persist": ArmCapabilitySpec(
        arm="D_exec_persist",
        can_exec_python=True,
        persist_across_turns=True,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "run_python", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (ISOLATED PYTHON EXECUTION, EPISODE-PERSISTENT WORKSPACE):\n"
            "- Optional tools available before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`, `run_python`.\n"
            "- You may run self-written Python 3 in an offline sandboxed `/work` directory via `run_python`.\n"
            "- Permitted files you save in `/work` persist across rounds of this episode for this role only; use `workspace_list` / `workspace_read` / `run_python` to reuse prior files or data.\n"
            "- You may also call `submit_message` directly without calling any workspace tool.\n"
            "- In the final answer prompt after chat ends, respond directly without tools."
        ),
    ),
}


@dataclass(frozen=True)
class Phase13BudgetConfig:
    """Frozen equal-budget execution parameters across all 4 arms."""

    default_model: str = "deepseek-v4.1-flash-1017"
    default_reasoning_effort: str = "low"
    judge_model_alias: str = "p12-judge"
    max_inner_llm_calls: int = 7
    max_optional_tool_calls_k: int = 6
    max_tokens_per_turn: int = 16384
    max_tokens_final: int = 3500
    context_window_tokens: int = 128000
    max_tool_output_chars: int = 6000
    max_file_bytes: int = 32768
    max_workspace_files: int = 24
    max_workspace_total_bytes: int = 131072
    python_timeout_s: float = 10.0
    docker_image: str = "socialrsi-bash:py312"
    allowed_extensions: tuple[str, ...] = (".py", ".md", ".json", ".txt", ".csv")


FROZEN_BUDGET = Phase13BudgetConfig()


def load_frozen_skill(path: Path | None = None) -> tuple[str, str]:
    """Load `phase12/SKILL_P12.md` verbatim and return `(text, sha256_hex)`."""
    p = path or SKILL_P12_PATH
    text = p.read_text(encoding="utf-8").strip()
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, sha


def build_phase13_addendum(arm: Phase13Arm, skill_path: Path | None = None) -> str:
    """Return identical frozen SKILL text plus minimal permission-only workspace interface note."""
    skill_text, _ = load_frozen_skill(skill_path)
    spec = ARM_SPECS[arm]
    return f"{skill_text}\n\n## Tool & Workspace Permissions\n{spec.interface_note}"
