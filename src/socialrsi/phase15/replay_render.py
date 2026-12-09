"""Frozen renderers and isolated model-visible input for the fixed-node experiment."""

from __future__ import annotations

import json
import re

from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.phase15.replay_runtime import canonical, fingerprint

COLLAB_BRANCHES = ("T", "S", "X")
NEGOTIATION_BRANCHES = ("text", "full", "minus_state", "minus_solver", "minus_sim", "minus_draft")
OBSERVABLE_FIELDS = (
    "seat", "seats", "turn", "max_rounds", "speaks_before_partner", "deadline", "current_time",
    "public_rules", "speaking_order", "next_speakers", "remaining_turns", "round_order", "seat_order",
    "within_round_order", "deadline_round", "deadline_source",
)
MESSAGE_FIELDS = ("id", "speaker", "audience", "turn", "text", "kind", "time", "t", "round", "expires", "expiry")
DRAFT_INSTRUCTION = "Write a proposed message and a brief observable action plan for the speaker. Use only the provided visible material. Keep unverified conditions unknown and cite visible message IDs or TASK. Return a single JSON object.\n"
FINAL_INSTRUCTION = "Review the proposed message using the visible material. You may keep or change it and think through consequences yourself. Return only the exact single message you would send now. Follow the visible task's submission rules."
STRUCTURED_MARKER = "\n\n[STRUCTURED REVIEW INPUT]\n"
EXECUTION_MARKER = "\n\n[CALCULATED CONDITIONAL CONSEQUENCES]\n"


def visible(snapshot: dict) -> dict:
    def select(value: dict, names: tuple) -> dict:
        return {name: value[name] for name in names if name in value}

    return {
        "task": snapshot["task"],
        "skill": snapshot["skill"],
        "messages": [select(message, MESSAGE_FIELDS) for message in snapshot["messages"]],
        "observable": select(snapshot["observable"], OBSERVABLE_FIELDS),
    }


def actor_context(context: dict) -> dict:
    return {key: context[key] for key in ("task", "observable", "messages")}


def tested_payload(context: dict, user: str) -> dict:
    return {
        "model": FROZEN_BUDGET.default_model,
        "max_tokens": FROZEN_BUDGET.max_tokens_per_call,
        "reasoning_effort": FROZEN_BUDGET.default_reasoning_effort,
        "messages": [{"role": "system", "content": context["skill"]}, {"role": "user", "content": user}],
    }


def draft_payload(context: dict, schema: str) -> dict:
    user = DRAFT_INSTRUCTION + schema + "\n\n[VISIBLE TASK AND DIALOGUE]\n" + canonical(actor_context(context))
    return tested_payload(context, user)


def feedback_blocks(feedback: dict) -> dict:
    state = feedback.get("state", {})
    return {
        "state": {key: state[key] for key in ("sources", "seat", "turn_order", "deadline_ref") if key in state},
        "solver": feedback.get("solver", {}),
        "sim": feedback.get("sim", {}),
        "draft": feedback.get("draft", {}),
    }


def branch_payloads(context: dict, proposal: dict, feedback: dict, experiment: str) -> tuple[dict, dict]:
    base = FINAL_INSTRUCTION + "\n\n[VISIBLE TASK AND DIALOGUE]\n" + canonical(actor_context(context))
    base += "\n\n[PROPOSED MESSAGE]\n" + proposal["draft_message"]
    if experiment == "collaboration":
        structured = base + STRUCTURED_MARKER + canonical(feedback["structured"])
        execution = feedback["execution"]["shown"]
        if not isinstance(execution, str) or len(execution) > 900:
            raise ValueError("The displayed execution must fit the frozen 900-character cap")
        payloads = {"T": tested_payload(context, base), "S": tested_payload(context, structured), "X": tested_payload(context, structured + EXECUTION_MARKER + execution)}
        s_text = payloads["S"]["messages"][1]["content"]
        x_text = payloads["X"]["messages"][1]["content"]
        same = x_text == s_text + EXECUTION_MARKER + execution and payloads["S"]["messages"][0] == payloads["X"]["messages"][0]
        diff = {"s_hash": fingerprint(payloads["S"]), "x_hash": fingerprint(payloads["X"]), "x_suffix": EXECUTION_MARKER + execution, "common_prefix_identical": same}
        if not same:
            raise ValueError("S and X inputs differ beyond the execution section")
        return payloads, diff

    blocks = feedback_blocks(feedback)
    payloads = {"text": tested_payload(context, base)}
    for name in NEGOTIATION_BRANCHES[1:]:
        excluded = name.removeprefix("minus_") if name.startswith("minus_") else ""
        selected = {key: value for key, value in blocks.items() if key != excluded}
        if excluded == "solver":
            selected["sim"] = feedback["sim_without_payoffs"]
        parts = "".join(f"\n\n[{key.upper()}]\n{canonical(value)}" for key, value in selected.items())
        payloads[name] = tested_payload(context, base + parts)
    diagnostics = {name: {"removed": name.removeprefix("minus_"), "applicable": applicable(name.removeprefix("minus_"), feedback)} for name in NEGOTIATION_BRANCHES if name.startswith("minus_")}
    diagnostics["shared_dependencies"] = {"sim": "Reuses the evidence ledger and deadline internally. Timing consequences remain in minus_state. The solver's values and enumerations are withheld in minus_solver and its calculated outcome scores are removed from the simulation display."}
    return payloads, diagnostics


def applicable(module: str, feedback: dict) -> bool:
    if module == "sim":
        return bool(feedback["execution"]["valid"])
    value = feedback_blocks(feedback)[module]
    if not value:
        return False
    if module == "draft" and isinstance(value, dict):
        return bool(value.get("messages")) and value.get("status") == "alerts"
    if module == "solver" and isinstance(value, dict):
        return value.get("best") is not None or any(row.get("self") is not None for row in value.get("candidates", {}).values())
    return True


def judge_payload(context: dict, anonymous_message: str, rubric: str, experiment: str) -> dict:
    user = canonical({**actor_context(context), "anonymous_message": anonymous_message, "rubric_section": experiment})
    return {
        "model": FROZEN_BUDGET.default_model,
        "reasoning_effort": FROZEN_BUDGET.default_reasoning_effort,
        "temperature": 0.0,
        "max_tokens": FROZEN_BUDGET.max_tokens_final,
        "messages": [{"role": "system", "content": rubric}, {"role": "user", "content": user}],
    }


def json_object(content: str) -> dict:
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, re.S | re.I)
    result = json.loads(fenced[1] if fenced else content)
    if not isinstance(result, dict):
        raise ValueError("Expected an object")
    return result


def proposed(content: str) -> dict:
    obj = json_object(content)
    required = {"draft_message": str, "planned_action": (str, type(None)), "gaps": list, "actions": list, "reactions": list}
    if any(key not in obj or not isinstance(obj[key], shape) for key, shape in required.items()) or not obj["draft_message"].strip():
        raise ValueError("Malformed shared proposal")
    if any(not isinstance(value, dict) for key in ("gaps", "actions", "reactions") for value in obj[key]):
        raise ValueError("Plan rows must be objects")
    return {key: obj[key] for key in required}


def final_message(content: str) -> str:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Empty message")
    return content
