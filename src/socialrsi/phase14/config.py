"""Phase 14 configuration: 4 arms (B_notes, D_exec, E_tools, F_full), frozen SKILLs, and equal budgets."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Literal

from socialrsi.archive import repo_path

ROOT_DIR = Path(__file__).resolve().parents[3]
SKILL_NEGOTIATION_PATH = repo_path(ROOT_DIR, "phase12") / "SKILL_P12.md"
SKILL_COLLAB_PATH = repo_path(ROOT_DIR, "phase10") / "SKILL_UNIVERSAL.md"

Phase14Arm = Literal["B_notes", "D_exec", "E_tools", "F_full"]
ALL_PHASE14_ARMS: tuple[Phase14Arm, ...] = (
    "B_notes",
    "D_exec",
    "E_tools",
    "F_full",
)

SkillFamily = Literal["negotiation", "general_collab"]


@dataclass(frozen=True)
class Phase14ArmSpec:
    arm: Phase14Arm
    persist_notes: bool
    can_exec_python: bool
    has_prebuilt_tools: bool
    auto_delta_summary: bool
    tool_names: tuple[str, ...]
    interface_note: str


PREBUILT_TOOL_NAMES = (
    "state_update",
    "state_query",
    "solve_options",
    "simulate_branches",
    "check_draft",
)

_PREBUILT_INTERFACE_DOC = (
    "- Prebuilt social-reasoning tools available:\n"
    "  * `state_update`: Batch-record/update/supersede/withdraw structured facts, offers, commitments, constraints, assumptions, or open questions with message ID provenance (Ex: `updates=[{\"op\":\"add\",\"kind\":\"offer\",\"actor\":\"Partner\",\"subject\":\"lab_slot\",\"key\":\"alloc\",\"value\":\"2A+1B\",\"source_msg_id\":\"M0001\"}]`; `confirm`/`withdraw` may use `entry_id` or matching `(kind, subject, key)`).\n"
    "  * `state_query`: Query active entries, conflicts, open questions, and reply-window counts by kind/actor/status.\n"
    "  * `solve_options`: Solve `integer_split` (`params={'items':{'A':3,'B':3},'self_values':{'A':5},'partner_values':{'A':1}}`), `options` (`params={'issues':{'slot':{'AM':[10,8]}}}`), or `schedule` (`params={'start_place':'Hub','start_time':'09:00','travel_minutes':..., 'tasks':[...]}`), keeping unknown values unknown.\n"
    "  * `simulate_branches`: Register competing partner hypotheses and deterministically simulate `own_action -> partner_reaction -> next_own_choice` branches from a read-only snapshot (Ex: `actions=[{\"name\":\"counter\",\"kind\":\"counter\",\"payoff\":50}]`).\n"
    "  * `check_draft`: Non-blocking pre-send check of your draft text against active entries, conservation, and reply window.\n"
    "- A brief `[AUTO STATE DELTA]` summary is shown each turn summarizing recent visible events and registered state changes."
)

ARM_SPECS: dict[Phase14Arm, Phase14ArmSpec] = {
    "B_notes": Phase14ArmSpec(
        arm="B_notes",
        persist_notes=True,
        can_exec_python=False,
        has_prebuilt_tools=False,
        auto_delta_summary=False,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (PERSISTENT NOTES ONLY, NO CODE EXECUTION, NO PREBUILT TOOLS):\n"
            "- Optional tools before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`.\n"
            "- Files you save persist across turns within this episode for this role only.\n"
            "- You may also call `submit_message` directly; in the final answer prompt, answer directly with no tools."
        ),
    ),
    "D_exec": Phase14ArmSpec(
        arm="D_exec",
        persist_notes=True,
        can_exec_python=True,
        has_prebuilt_tools=False,
        auto_delta_summary=False,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "run_python", "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (PERSISTENT WORKSPACE + ISOLATED PYTHON 3, NO PREBUILT TOOLS):\n"
            "- Optional tools before `submit_message`: `workspace_list`, `workspace_read`, `workspace_write`, `run_python`.\n"
            "- You may run self-written Python 3 (`python3 -I`) in an offline isolated `/work` container.\n"
            "- Files you save persist across turns within this episode for this role only.\n"
            "- You may also call `submit_message` directly; in the final answer prompt, answer directly with no tools."
        ),
    ),
    "E_tools": Phase14ArmSpec(
        arm="E_tools",
        persist_notes=True,
        can_exec_python=False,
        has_prebuilt_tools=True,
        auto_delta_summary=True,
        tool_names=("workspace_list", "workspace_read", "workspace_write", *PREBUILT_TOOL_NAMES, "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (PERSISTENT NOTES + PREBUILT SOCIAL TOOLS, NO ARBITRARY CODE EXECUTION):\n"
            "- Optional note tools: `workspace_list`, `workspace_read`, `workspace_write` (persistent within episode).\n"
            f"{_PREBUILT_INTERFACE_DOC}\n"
            "- Arbitrary Python/shell execution is disabled in this configuration.\n"
            "- You may also call `submit_message` directly; in the final answer prompt, answer directly with no tools."
        ),
    ),
    "F_full": Phase14ArmSpec(
        arm="F_full",
        persist_notes=True,
        can_exec_python=True,
        has_prebuilt_tools=True,
        auto_delta_summary=True,
        tool_names=("workspace_list", "workspace_read", "workspace_write", "run_python", *PREBUILT_TOOL_NAMES, "submit_message"),
        interface_note=(
            "WORKSPACE INTERFACE (PERSISTENT WORKSPACE + ISOLATED PYTHON 3 + PREBUILT SOCIAL TOOLS):\n"
            "- Optional note & code tools: `workspace_list`, `workspace_read`, `workspace_write`, `run_python` (offline isolated `/work`).\n"
            f"{_PREBUILT_INTERFACE_DOC}\n"
            "- You may also call `submit_message` directly; in the final answer prompt, answer directly with no tools."
        ),
    ),
}


@dataclass(frozen=True)
class Phase14BudgetConfig:
    """Frozen equal budgets separating per-call vs per-turn cumulative ceilings."""

    default_model: str = "deepseek-v4.1-flash-1017"
    default_reasoning_effort: str = "low"
    partner_model_alias: str = "p14-partner"
    judge_model_alias: str = "p14-judge"
    max_inner_llm_calls_per_turn: int = 7
    max_optional_tool_calls_k_per_turn: int = 6
    max_tokens_per_call: int = 16384
    max_cumulative_completion_tokens_per_turn: int = 32768
    max_tokens_final: int = 3500
    context_window_tokens: int = 128000
    max_tool_output_chars: int = 6000
    max_auto_delta_chars: int = 900
    max_file_bytes: int = 32768
    max_workspace_files: int = 24
    max_workspace_total_bytes: int = 131072
    python_timeout_s: float = 10.0
    docker_image: str = "socialrsi-bash:py312"
    allowed_extensions: tuple[str, ...] = (".py", ".md", ".json", ".txt", ".csv")


FROZEN_BUDGET = Phase14BudgetConfig()
DEFAULT_PHASE14_MODEL = FROZEN_BUDGET.default_model
DEFAULT_REASONING_EFFORT = FROZEN_BUDGET.default_reasoning_effort


def load_skill_for_family(family: SkillFamily) -> tuple[str, str, str]:
    """Return `(rel_path, text, sha256_hex)` for the verbatim frozen SKILL of the scenario family."""
    p = SKILL_NEGOTIATION_PATH if family == "negotiation" else SKILL_COLLAB_PATH
    rel = p.relative_to(ROOT_DIR).as_posix().removeprefix("docs/archive/")
    text = p.read_text(encoding="utf-8").strip()
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return rel, text, sha


def build_phase14_addendum(arm: Phase14Arm, family: SkillFamily) -> str:
    """Attach permission-only interface notes below the identical frozen SKILL text."""
    _, skill_text, _ = load_skill_for_family(family)
    spec = ARM_SPECS[arm]
    return f"{skill_text}\n\n## Tool & Workspace Permissions\n{spec.interface_note}"
