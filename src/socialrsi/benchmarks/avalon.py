"""Avalon-ToM-Bench adapter matching official yenshan0530/Avalon-ToM-Bench prompts and scoring."""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from socialrsi.benchmarks.base import EvalItem, ParsedAnswer
from socialrsi.env import DEFAULT_WORKSPACE_ROOT

SPLIT_META = {
    "rules": ("rules_exam", "rules"),
    "merlin_percival_morgana": ("Perspective-Taking", "epistemic_inference"),
    "lady_of_lake": ("Strategic Signaling", "epistemic_action"),
    "switching_suspicion": ("Intention Attribution", "motivational_inference"),
    "evil_protocol": ("Tacit Coordination", "motivational_action"),
}

ADAPTED_EXPLICIT_MS_SUFFIX = (
    "\n\nBefore answering, explicitly reason through three steps:\n"
    "1. Private knowledge: What role-specific hidden information does the designated seat hold?\n"
    "2. Legitimate observations: Which public events or actions can that seat legitimately observe?\n"
    "3. Forbidden knowledge: What hidden roles or information must that seat NOT assume?\n"
    "Then conclude with a final line: 'ANSWER: Yes' or 'ANSWER: No'."
)


def _pov_line(item: dict[str, Any]) -> str:
    md = item.get("metadata") or {}
    role, name = md.get("pov_role"), md.get("pov_name")
    if role and name:
        return (
            f"You are {name}, playing the role of {role}. Reason strictly from what "
            f"{name} can legitimately know in that seat — do not use any player's hidden information you could not have."
        )
    if role:
        return (
            f"You are playing the role of {role}. Reason strictly from what that role "
            f"can legitimately know — do not use hidden information that role could not have."
        )
    return ""


def _scenario_block(item: dict[str, Any], factmode: str) -> str:
    """Faithfully matches external/Avalon-ToM-Bench/eval/run_tf.py::scenario_block."""
    parts: list[str] = []
    pov = _pov_line(item)
    if pov:
        parts.append(pov)
    if factmode in ("full", "inject") and item.get("fact"):
        parts.append("SETUP:\n" + item["fact"])
    elif factmode == "strip" and (item.get("fact_povonly") or item.get("fact")):
        parts.append("SETUP:\n" + (item.get("fact_povonly") or item["fact"]))
    if item.get("history"):
        parts.append("WHAT HAS HAPPENED:\n" + item["history"])
    return "\n\n".join(parts)


def build_avalon_prompt(item: dict[str, Any], *, factmode: str = "full", explicit_ms_scaffold: bool = False) -> str:
    """Matches binary_prompts for boolean items in run_tf.py."""
    ctx = _scenario_block(item, factmode)
    head = (ctx + "\n\n") if ctx else ""
    body = (
        f"{head}Is the following statement a VALID, well-reasoned inference "
        f"given the game's information rules?\n\n"
        f"STATEMENT: {item['question']}\n\n"
        f"Answer Yes or No. End with a line: 'ANSWER: Yes' or 'ANSWER: No'."
    )
    if explicit_ms_scaffold:
        body += ADAPTED_EXPLICIT_MS_SUFFIX
    return body


def parse_avalon_bool(text: str | None) -> tuple[str | None, str, str]:
    """Matches external/Avalon-ToM-Bench/eval/run_tf.py::parse_bool with explicit status."""
    if text is None or not text.strip():
        return None, "empty", "empty_response"

    low = text.lower()
    # Ignore echoed prompt instruction
    low = re.sub(
        r"['\"]?answer\s*[:=]\s*(?:yes|true)['\"]?\s*or\s*['\"]?answer\s*[:=]\s*(?:no|false)['\"]?",
        " ",
        low,
    )
    # 1. Explicit ANSWER: <bool>
    m = re.findall(r"answer\s*(?:[:=]|\bis\b)\s*[\*\"'\s]*(true|false|yes|no)\b", low)
    if m:
        val = "Yes" if m[-1] in ("yes", "true") else "No"
        return val, "ok", "explicit_answer_line"

    # 2. Tail restatement
    tail = low[-500:]
    if re.search(r"\b(not a valid|is not valid|invalid|is false|is incorrect|statement is false)\b", tail):
        return "No", "ok", "tail_restatement"
    if re.search(r"\b(is a valid|is valid|is true|is correct|statement is true)\b", tail):
        return "Yes", "ok", "tail_restatement"

    # 3. Standalone final line token
    for line in reversed(text.strip().splitlines()):
        w = re.sub(r"[^a-z]", "", line.lower())
        if w in ("yes", "true"):
            return "Yes", "ok", "final_line_token"
        if w in ("no", "false"):
            return "No", "ok", "final_line_token"
        if w:
            break

    return None, "unparseable", f"no_bool_verdict:{text.strip()[-80:]}"


class AvalonAdapter:
    """Adapter for Avalon-ToM-Bench (408 balanced ToM items + 34 rules exam items)."""

    name = "avalon"

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or DEFAULT_WORKSPACE_ROOT).resolve()
        self.repo_dir = self.root / "external" / "Avalon-ToM-Bench"
        self.data_dir = self.repo_dir / "data"
        self.sys_prompt = (self.repo_dir / "eval" / "sys_prompt.txt").read_text(encoding="utf-8").strip()

    def _select_items(self, rows: list[dict[str, Any]], limit: int | None, seed: int) -> list[dict[str, Any]]:
        if limit is None or limit >= len(rows):
            return rows
        rng = random.Random(seed)
        trues = [r for r in rows if r["answer"][0] == "True"]
        falses = [r for r in rows if r["answer"][0] == "False"]
        rng.shuffle(trues)
        rng.shuffle(falses)
        out: list[dict[str, Any]] = []
        i = 0
        while len(out) < limit and (i < len(trues) or i < len(falses)):
            if i < len(trues) and len(out) < limit:
                out.append(trues[i])
            if i < len(falses) and len(out) < limit:
                out.append(falses[i])
            i += 1
        return out

    def load_items(
        self,
        *,
        prompt_mode: str = "main",
        tasks: list[str] | None = None,
        limit: int | None = None,
        seed: int = 42,
        prior_predictions: dict[str, str | None] | None = None,
        options: dict[str, Any] | None = None,
    ) -> list[EvalItem]:
        tom_rows = json.loads((self.data_dir / "avalon_tom.json").read_text(encoding="utf-8"))
        rules_rows = json.loads((self.data_dir / "rules_exam.json").read_text(encoding="utf-8"))

        default_tasks = ["rules", "merlin_percival_morgana", "lady_of_lake", "switching_suspicion", "evil_protocol"]
        if tasks == ["tom"]:
            chosen_tasks = ["merlin_percival_morgana", "lady_of_lake", "switching_suspicion", "evil_protocol"]
        else:
            chosen_tasks = tasks or default_tasks

        opts = options or {}
        factmode = "full"
        explicit_ms = False
        if prompt_mode == "abl_gt_strip":
            factmode = "strip"
        elif prompt_mode == "abl_nofacts":
            factmode = "none"
        elif prompt_mode == "adapted_explicit_ms":
            factmode = opts.get("factmode", "full")
            explicit_ms = True
        elif prompt_mode != "main":
            raise ValueError(f"Unknown Avalon prompt_mode: {prompt_mode}")

        by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in tom_rows:
            by_split[r["split"]].append(r)
        by_split["rules"] = rules_rows

        items: list[EvalItem] = []
        for task in chosen_tasks:
            if task not in SPLIT_META:
                raise ValueError(f"Unknown Avalon task/split: {task}")
            ability_label, cog_role = SPLIT_META[task]
            raw_rows = self._select_items(list(by_split[task]), limit, seed + len(items))
            for r in raw_rows:
                # Rules exam always uses full context (no hidden POV strip)
                effective_factmode = "full" if task == "rules" else factmode
                use_ms_scaffold = explicit_ms and task != "rules"
                prompt = build_avalon_prompt(r, factmode=effective_factmode, explicit_ms_scaffold=use_ms_scaffold)
                gold_yes_no = "Yes" if r["answer"][0] == "True" else "No"
                cluster_id = "-".join(r["id"].split("-")[:2])
                items.append(
                    EvalItem(
                        benchmark=self.name,
                        sample_id=r["id"],
                        scenario_id=cluster_id,
                        task=task,
                        cognitive_role=cog_role,
                        gold_answer=gold_yes_no,
                        messages=[
                            {"role": "system", "content": self.sys_prompt},
                            {"role": "user", "content": prompt},
                        ],
                        metadata={
                            "ability": ability_label,
                            "split": r["split"],
                            "factmode": effective_factmode,
                            "prompt_mode": prompt_mode,
                            "pov_role": (r.get("metadata") or {}).get("pov_role"),
                            "pov_ablation": (r.get("metadata") or {}).get("pov_ablation"),
                        },
                    )
                )
        return items

    def parse_and_score(self, item: EvalItem, content: str | None, api_ok: bool = True) -> ParsedAnswer:
        if not api_ok:
            return ParsedAnswer(predicted=None, is_correct=False, parse_status="api_error", parser_detail="api_failed")
        pred, status, detail = parse_avalon_bool(content)
        is_correct = (pred == item.gold_answer) if status == "ok" else False
        return ParsedAnswer(predicted=pred, is_correct=is_correct, parse_status=status, parser_detail=detail)
