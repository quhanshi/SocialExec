"""Parity-aligned G0_text, G1_record, and G2_solver agents for AgentWorld Stage 2."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import requests

from socialrsi.archive import repo_path
from socialrsi.env import ModelCredentials
from socialrsi.phase8.aw_solver import solve_crafting_state
from socialrsi.phase8.scenarios import MotherTemplate, ScenarioSpec

ROOT_DIR = Path(__file__).resolve().parents[3]
SHARED_SKILL_PATH = repo_path(ROOT_DIR, "phase8") / "SKILL.md"

GAME_ACTION_NAMES = ("craft_item", "chat", "sleep", "complete")


def load_phase8_skill_text(path: Path | None = None) -> str:
    """Load the identical shared Stage 2 skill body used by all arms."""
    p = path or SHARED_SKILL_PATH
    return p.read_text(encoding="utf-8").strip()


GAME_ACTION_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "craft_item",
            "description": "Craft an item using the specified crafting skill. Requires verified materials in your own inventory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill": {
                        "type": "string",
                        "enum": ["Crafting", "Smithing", "Fletching", "Cooking", "Smelting"],
                        "description": "Crafting skill for the recipe.",
                    },
                    "itemKey": {
                        "type": "string",
                        "description": "Exact item key to craft (e.g. stick, arrow, bowlmedium, stew2).",
                    },
                    "count": {
                        "type": "integer",
                        "enum": [1, 5, 10],
                        "description": "Number of batches to craft (default 1).",
                    },
                },
                "required": ["skill", "itemKey"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "chat",
            "description": "Send a global chat message to teammates (e.g. asking a teammate to transfer missing verified items).",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "Concise global chat message.",
                    }
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sleep",
            "description": "Wait one turn for promised deliveries when no local craft or query action helps.",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {
                        "type": "integer",
                        "description": "Seconds to wait (1 to 60).",
                    }
                },
                "required": ["seconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete",
            "description": "Finish the task once the goal item is verified in your own inventory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "response": {
                        "type": "string",
                        "description": "Summary of completion.",
                    }
                },
                "required": ["response"],
            },
        },
    },
]

NOTE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "write_note",
            "description": (
                "Save your structured episode draft (verified items, teammate chat claims, missing items, and next plan). "
                "Does not consume your game turn."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "verified_items": {
                        "type": "object",
                        "description": "Map of item_key -> integer count confirmed in your own verified_inventory.",
                    },
                    "claimed_deliveries": {
                        "type": "object",
                        "description": "Map of item_key -> integer count teammates claimed in chat (not yet verified).",
                    },
                    "missing_items": {
                        "type": "object",
                        "description": "Map of item_key -> integer shortfall still needed for the goal.",
                    },
                    "plan": {
                        "type": "string",
                        "description": "Short action plan before committing your game action.",
                    },
                },
                "required": ["verified_items", "plan"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_note",
            "description": "Read the structured episode draft saved earlier in this episode. Does not consume your game turn.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

SOLVER_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "check_plan",
        "description": (
            "Run the deterministic recipe/inventory branch solver on your auto-bound verified_inventory and recipes. "
            "Optionally pass claimed_items and pending_delivery_promised from teammate chat. Does not consume your game turn."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "claimed_items": {
                    "type": "object",
                    "description": "Optional map of item_key -> count that a teammate claimed to have sent.",
                },
                "pending_delivery_promised": {
                    "type": "boolean",
                    "description": "True if a teammate promised a future delivery without claiming it already arrived.",
                },
            },
            "required": [],
        },
    },
}


def get_arm_tools(arm: str) -> list[dict[str, Any]]:
    """Return exact OpenAI tool schemas isolated per experimental arm."""
    if arm == "G0_text":
        return list(GAME_ACTION_TOOLS)
    if arm == "G1_record":
        return list(GAME_ACTION_TOOLS) + list(NOTE_TOOLS)
    if arm == "G2_solver":
        return list(GAME_ACTION_TOOLS) + list(NOTE_TOOLS) + [SOLVER_TOOL]
    raise ValueError(f"Unknown arm: {arm}")


def build_arm_system_prompt(arm: str, *, skill_path: Path | None = None) -> str:
    """Build identical shared skill prompt with minimal arm-specific tool contract."""
    skill_body = load_phase8_skill_text(skill_path)
    if arm == "G0_text":
        suffix = (
            "\n\n## Tool Protocol (Direct Mode)\n"
            "Call exactly ONE game action tool (`craft_item`, `chat`, `sleep`, or `complete`) per round."
        )
    elif arm == "G1_record":
        suffix = (
            "\n\n## Tool Protocol (Draft Record Mode)\n"
            "You also have `write_note` and `read_note` (up to 4 tool steps per round). "
            "Your verified inventory is auto-bound in each round message. "
            "Use notes if helpful to separate verified inventory from teammate claims, then finish the turn "
            "by calling exactly ONE game action (`craft_item`, `chat`, `sleep`, or `complete`)."
        )
    elif arm == "G2_solver":
        suffix = (
            "\n\n## Tool Protocol (Draft + Deterministic Solver Mode)\n"
            "You have `write_note`, `read_note`, and `check_plan` (up to 4 tool steps per round). "
            "Your verified inventory is auto-bound directly into `check_plan`. "
            "Call `check_plan` to check which steps are verified-feasible now, what is missing, and any claim discrepancies, "
            "then finish the turn by calling exactly ONE game action (`craft_item`, `chat`, `sleep`, or `complete`)."
        )
    else:
        raise ValueError(f"Unknown arm: {arm}")
    return f"{skill_body}{suffix}"


def _format_recipes_text(template: MotherTemplate) -> str:
    lines = []
    for r in template.recipes:
        reqs = " + ".join(f"{cnt}x {k}" for k, cnt in r.requirements.items())
        lines.append(
            f"- `craft_item(skill={r.skill}, itemKey={r.item_key})`: {reqs} -> {r.output_count}x {r.item_key}"
        )
    return "\n".join(lines)


def build_round_user_prompt(
    *,
    scenario: ScenarioSpec,
    template: MotherTemplate,
    round_num: int,
    verified_inventory: dict[str, int],
    chat_lines: list[str],
    last_action_feedback: str,
) -> str:
    """Build strictly role-scoped user prompt for the current round."""
    clean_inv = {k: v for k, v in sorted(verified_inventory.items()) if v > 0}
    inv_json = json.dumps(clean_inv, ensure_ascii=False)
    chats_text = "\n".join(chat_lines) if chat_lines else "(no messages yet)"
    feedback_text = last_action_feedback or "(first round)"

    return (
        f"=== ROUND {round_num} / {scenario.max_rounds} ===\n"
        f"Role: {template.target_role}\n"
        f"Goal: Have at least {template.goal_count}x `{template.goal_item}` in YOUR OWN verified inventory.\n"
        f"\nRecipes:\n{_format_recipes_text(template)}\n"
        f"\nLast Round Action Result:\n{feedback_text}\n"
        f"\nYOUR OWN VERIFIED INVENTORY (from game server):\n{inv_json}\n"
        f"\nTEAM CHAT LOG (claims here are unverified until reflected in your inventory):\n{chats_text}\n"
        f"\nChoose the best action for Round {round_num}."
    )


from socialrsi.runtime.legacy_agentworld import Phase8LLMClient


def _parse_first_tool_call(body: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    choices = body.get("choices") or []
    if not choices:
        return None
    msg = choices[0].get("message") or {}
    tcalls = msg.get("tool_calls") or []
    if not tcalls:
        return None
    tc = tcalls[0]
    tc_id = str(tc.get("id") or "call_0")
    fn = tc.get("function") or {}
    name = str(fn.get("name") or "")
    args_raw = fn.get("arguments") or "{}"
    try:
        args = json.loads(args_raw) if isinstance(args_raw, str) else dict(args_raw)
    except json.JSONDecodeError:
        args = {}
    # Sanitize occasional gateway DSML/XML leakage inside string argument values (e.g. "Fletching</parameter>...").
    cleaned_args: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and ("</parameter" in v or "DSML" in v or "\n<" in v):
            cleaned_args[k] = v.split("<", 1)[0].strip()
        else:
            cleaned_args[k] = v
    return tc_id, name, cleaned_args


@dataclass
class Phase8TargetAgent:
    """Runs one target role turn for G0_text, G1_record, or G2_solver."""

    arm: str
    client: Phase8LLMClient
    template: MotherTemplate
    scenario: ScenarioSpec
    max_inner_steps: int = 4
    skill_path: Path | None = None
    note_state: dict[str, Any] | None = None
    conversation_messages: list[dict[str, Any]] = field(default_factory=list)
    turn_traces: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        sys_prompt = build_arm_system_prompt(self.arm, skill_path=self.skill_path)
        self.conversation_messages = [{"role": "system", "content": sys_prompt}]

    def decide_game_action(
        self,
        *,
        round_num: int,
        verified_inventory: dict[str, int],
        chat_lines: list[str],
        last_action_feedback: str,
    ) -> dict[str, Any]:
        """Run up to `max_inner_steps` (1 for G0) and return chosen native game action."""
        user_msg = build_round_user_prompt(
            scenario=self.scenario,
            template=self.template,
            round_num=round_num,
            verified_inventory=verified_inventory,
            chat_lines=chat_lines,
            last_action_feedback=last_action_feedback,
        )
        self.conversation_messages.append({"role": "user", "content": user_msg})

        tools = get_arm_tools(self.arm)
        step_limit = 1 if self.arm == "G0_text" else self.max_inner_steps
        inner_events: list[dict[str, Any]] = []
        chosen_action: dict[str, Any] | None = None

        for step_idx in range(1, step_limit + 1):
            # Force a game action on the final allowed inner step so round budget is respected.
            active_tools = GAME_ACTION_TOOLS if step_idx == step_limit else tools
            body = self.client.chat_tools(
                messages=self.conversation_messages,
                tools=active_tools,
                tool_choice="required",
            )
            assistant_msg = (body.get("choices") or [{}])[0].get("message") or {}
            self.conversation_messages.append(assistant_msg)

            parsed = _parse_first_tool_call(body)
            if parsed is None:
                chosen_action = {"name": "sleep", "arguments": {"seconds": 1}, "parse_fallback": True}
                self.conversation_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": "call_0",
                        "content": "Slept for 1 second(s).",
                    }
                )
                break

            tc_id, fn_name, fn_args = parsed
            # Overwrite assistant message arguments with cleaned args if gateway leaked DSML markers,
            # preventing in-context imitation on subsequent turns.
            if assistant_msg.get("tool_calls") and isinstance(assistant_msg["tool_calls"][0], dict):
                fn_obj = assistant_msg["tool_calls"][0].get("function")
                if isinstance(fn_obj, dict):
                    fn_obj["arguments"] = json.dumps(fn_args, ensure_ascii=False)

            if fn_name in GAME_ACTION_NAMES:
                chosen_action = {"name": fn_name, "arguments": fn_args, "tool_call_id": tc_id}
                inner_events.append({"step": step_idx, "tool": fn_name, "args": fn_args})
                break

            # Internal tool handling (does not consume external round)
            if fn_name == "write_note" and self.arm in ("G1_record", "G2_solver"):
                self.note_state = {
                    "round": round_num,
                    "verified_items": fn_args.get("verified_items") or {},
                    "claimed_deliveries": fn_args.get("claimed_deliveries") or {},
                    "missing_items": fn_args.get("missing_items") or {},
                    "plan": str(fn_args.get("plan") or ""),
                }
                tool_out = json.dumps({"status": "saved", "note": self.note_state}, ensure_ascii=False)
            elif fn_name == "read_note" and self.arm in ("G1_record", "G2_solver"):
                tool_out = json.dumps(
                    {"status": "ok", "note": self.note_state or {"empty": True}},
                    ensure_ascii=False,
                )
            elif fn_name == "check_plan" and self.arm == "G2_solver":
                solver_res = solve_crafting_state(
                    verified_inventory=verified_inventory,
                    recipes=self.template.recipes,
                    goal_item=self.template.goal_item,
                    goal_count=self.template.goal_count,
                    claimed_items=fn_args.get("claimed_items"),
                    pending_delivery_promised=bool(fn_args.get("pending_delivery_promised", False)),
                )
                tool_out = json.dumps(solver_res, ensure_ascii=False)
            else:
                tool_out = json.dumps({"status": "error", "message": f"Unsupported tool {fn_name} for {self.arm}"})

            inner_events.append(
                {"step": step_idx, "tool": fn_name, "args": fn_args, "output_preview": tool_out[:400]}
            )
            self.conversation_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": tool_out,
                }
            )

        if chosen_action is None:
            chosen_action = {"name": "sleep", "arguments": {"seconds": 1}, "parse_fallback": True}

        self.turn_traces.append(
            {
                "round": round_num,
                "verified_inventory": dict(verified_inventory),
                "inner_events": inner_events,
                "chosen_action": chosen_action,
            }
        )
        return chosen_action

    def record_game_tool_result(self, *, action: dict[str, Any], result_text: str) -> None:
        """Append the executed game tool response to message history."""
        tc_id = action.get("tool_call_id")
        if tc_id and not action.get("parse_fallback"):
            self.conversation_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(tc_id),
                    "content": result_text,
                }
            )
