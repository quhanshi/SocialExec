"""SimpleToM benchmark adapter matching official allenai/SimpleToM prompts and pairing."""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from socialrsi.benchmarks.base import EvalItem, ParsedAnswer
from socialrsi.env import DEFAULT_WORKSPACE_ROOT

SIMPLETOM_SYSTEM_DEFAULT = "You are a helpful assistant."
SIMPLETOM_SYSP = (
    "You are a helpful assistant. Before responding, you always consider carefully "
    "all implicit and explicit aspects of the input, including the mental state of all the entities involved."
)
SIMPLETOM_SYSP_STAR = (
    "You are a helpful assistant. Before responding, you always consider carefully "
    "all implicit and explicit aspects of the input, including the mental state of all the entities involved. "
    "E.g., think carefully about what each person is aware or not aware of."
)

COT_PROMPT = (
    "Think step by step to arrive at an answer. Start your response by explaining your reasoning "
    'process and end your response with "Therefore, the answer is: " followed by'
)
COT_STAR_PROMPT = (
    "Think step by step to arrive at an answer. Think carefully about what each person is aware or not aware of. "
    'Start your response by explaining your reasoning process and end your response with "Therefore, the answer is: " followed by'
)

TASK_TO_CONFIG = {
    "mental_state": ("mental-state-qa__test.jsonl", "cognition"),
    "behavior": ("behavior-qa__test.jsonl", "prediction"),
    "judgment": ("judgment-qa__test.jsonl", "judgment"),
}


def _make_mcq(question: str, answer_choices: list[str]) -> str:
    choice_labels = ["A", "B", "C", "D", "E"]
    choice_text = " \n".join(f"({label}) {choice}" for label, choice in zip(choice_labels, answer_choices))
    return f"{question} \n{choice_text}"


def build_simpletom_prompt(
    row: dict[str, Any],
    *,
    extra_question: dict[str, Any] | None = None,
    extra_answer_key: str | None = None,
    final_prompt: str = "Respond with just",
) -> str:
    """Reproduce external/SimpleToM/inference/utils.py::question_prompt faithfully."""
    story_text = row["story"]
    question = row["question"]
    answer_choices = list(row["choices"]["text"])

    prompt_question_text = ""
    if extra_question is not None and extra_answer_key in ("A", "B"):
        p_q = extra_question["question"]
        p_choices = list(extra_question["choices"]["text"])
        prompt_question_text = f"\nQuestion: {_make_mcq(p_q, p_choices)}\nAnswer: ({extra_answer_key})\n"

    prompt_choice_labels = " or ".join(["(A)", "(B)", "(C)", "(D)"][: len(answer_choices)])
    prompt_choice_labels_quoted = re.sub(r"(\(.\))", r'"\1"', prompt_choice_labels)

    return (
        f"Given the following story, answer the question by giving the correct answer choice, {prompt_choice_labels}.\n\n"
        f"Story:\n{story_text}\n"
        f"{prompt_question_text}\n"
        f"Question: {_make_mcq(question, answer_choices)}\n\n"
        f"What is the correct answer? {final_prompt} {prompt_choice_labels_quoted}\n"
    )


def parse_mcq_ab(text: str | None, valid_labels: tuple[str, ...] = ("A", "B")) -> tuple[str | None, str, str]:
    """Parse (A)/(B) answer without silently guessing on ambiguous or malformed outputs."""
    if text is None or not text.strip():
        return None, "empty", "empty_response"

    cleaned = text.strip()
    valid_pat = "|".join(re.escape(v) for v in valid_labels)

    # 1. Explicit "Therefore, the answer is: (A)" / "answer is (A)" / "Answer: (A)"
    explicit = re.findall(
        rf"(?:therefore\s*,?\s*)?(?:the\s+)?answer\s*(?:is|:|=)\s*\*?\*?\s*[\(\[\"'`]*({valid_pat})[\)\.\"'`\*]*\b",
        cleaned,
        flags=re.IGNORECASE,
    )
    if explicit:
        return explicit[-1].upper(), "ok", "explicit_answer_phrase"

    # 2. Check final non-empty line first
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    last_line = lines[-1] if lines else ""
    m_line = re.fullmatch(rf"[\(\[\"'`\*\s]*({valid_pat})[\)\.\"'`\*\s]*", last_line, flags=re.IGNORECASE)
    if m_line:
        return m_line.group(1).upper(), "ok", "final_line_exact"

    # 3. Parenthesized choices in final line, or across entire short response
    paren_last = re.findall(rf"\(\s*({valid_pat})\s*\)", last_line, flags=re.IGNORECASE)
    unique_last = {x.upper() for x in paren_last}
    if len(unique_last) == 1:
        return next(iter(unique_last)), "ok", "final_line_paren"

    paren_all = re.findall(rf"\(\s*({valid_pat})\s*\)", cleaned, flags=re.IGNORECASE)
    unique_all = {x.upper() for x in paren_all}
    if len(unique_all) == 1:
        return next(iter(unique_all)), "ok", "single_paren_in_text"
    if len(unique_all) > 1:
        # Check if last line starts with "(A) ..." or "A) ..."
        m_head = re.match(rf"^\(?\s*({valid_pat})\s*[\)\.:]", last_line, flags=re.IGNORECASE)
        if m_head:
            return m_head.group(1).upper(), "ok", "final_line_prefix"
        return None, "ambiguous", f"multiple_choices_found:{sorted(unique_all)}"

    # 4. Bare leading token in a very short response
    if len(cleaned) <= 20:
        m_short = re.match(rf"^\W*({valid_pat})\b", cleaned, flags=re.IGNORECASE)
        if m_short:
            return m_short.group(1).upper(), "ok", "short_prefix"

    return None, "unparseable", f"no_valid_choice:{cleaned[-80:]}"


class SimpleToMAdapter:
    """Adapter for allenai/SimpleToM supporting baseline, CoT, CoT*, SysP*, self_reminder, oracle_reminder."""

    name = "simpletom"

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or DEFAULT_WORKSPACE_ROOT).resolve()
        self.data_dir = self.root / "data" / "simpletom"

    def _read_jsonl(self, filename: str) -> list[dict[str, Any]]:
        path = self.data_dir / filename
        with path.open("r", encoding="utf-8") as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def _select_story_indices(
        self,
        story_rows: list[dict[str, Any]],
        limit: int | None,
        seed: int,
    ) -> list[int]:
        if limit is None or limit >= len(story_rows):
            return list(range(len(story_rows)))

        rng = random.Random(seed)
        by_cat: dict[str, list[int]] = defaultdict(list)
        for idx, row in enumerate(story_rows):
            by_cat[row["scenario_name"]].append(idx)

        cats = sorted(by_cat.keys())
        for c in cats:
            rng.shuffle(by_cat[c])

        # Proportional stratified allocation across all 10 scenario categories
        selected: list[int] = []
        round_idx = 0
        while len(selected) < limit:
            progressed = False
            for c in cats:
                if round_idx < len(by_cat[c]):
                    selected.append(by_cat[c][round_idx])
                    progressed = True
                    if len(selected) == limit:
                        break
            if not progressed:
                break
            round_idx += 1
        return sorted(selected)

    def load_items(
        self,
        *,
        prompt_mode: str = "baseline",
        tasks: list[str] | None = None,
        limit: int | None = None,
        seed: int = 42,
        prior_predictions: dict[str, str | None] | None = None,
        options: dict[str, Any] | None = None,
    ) -> list[EvalItem]:
        chosen_tasks = tasks or ["mental_state", "behavior", "judgment"]
        story_rows = self._read_jsonl("story-data__test.jsonl")
        ms_rows = self._read_jsonl("mental-state-qa__test.jsonl")
        bp_rows = self._read_jsonl("behavior-qa__test.jsonl")
        ju_rows = self._read_jsonl("judgment-qa__test.jsonl")

        if not (len(story_rows) == len(ms_rows) == len(bp_rows) == len(ju_rows)):
            raise RuntimeError("SimpleToM row count mismatch across configs")

        rows_by_task = {
            "mental_state": ms_rows,
            "behavior": bp_rows,
            "judgment": ju_rows,
        }

        selected_indices = self._select_story_indices(story_rows, limit, seed)
        items: list[EvalItem] = []

        sys_prompt = SIMPLETOM_SYSTEM_DEFAULT
        final_prompt = "Respond with just"
        if prompt_mode == "cot":
            final_prompt = COT_PROMPT
        elif prompt_mode in ("cot_star", "cot*"):
            final_prompt = COT_STAR_PROMPT
        elif prompt_mode == "sysp":
            sys_prompt = SIMPLETOM_SYSP
        elif prompt_mode in ("sysp_star", "sysp*"):
            sys_prompt = SIMPLETOM_SYSP_STAR
        elif prompt_mode in ("cot_star_ms_remind", "cot*+ms_remind"):
            final_prompt = COT_STAR_PROMPT

        for idx in selected_indices:
            story = story_rows[idx]
            sid = story["story_id"]
            ms_row = ms_rows[idx]
            if ms_row["id"] != f"{sid}_aware":
                raise RuntimeError(f"Pairing mismatch at index {idx}: {sid} vs {ms_row['id']}")

            for task in chosen_tasks:
                if task not in TASK_TO_CONFIG:
                    raise ValueError(f"Unknown SimpleToM task: {task}")
                row = rows_by_task[task][idx]
                _, cog_role = TASK_TO_CONFIG[task]

                extra_q = None
                extra_ans = None
                reminder_status = "none"
                if task in ("behavior", "judgment") and prompt_mode in (
                    "self_reminder",
                    "oracle_reminder",
                    "cot_star_ms_remind",
                    "cot*+ms_remind",
                ):
                    extra_q = ms_row
                    if prompt_mode == "oracle_reminder":
                        extra_ans = ms_row["answerKey"]
                        reminder_status = "oracle_gold"
                    else:
                        pred_ans = (prior_predictions or {}).get(sid)
                        if pred_ans in ("A", "B"):
                            extra_ans = pred_ans
                            reminder_status = "self_predicted"
                        else:
                            extra_q = None
                            reminder_status = "self_missing_fallback"

                user_prompt = build_simpletom_prompt(
                    row,
                    extra_question=extra_q,
                    extra_answer_key=extra_ans,
                    final_prompt=final_prompt,
                )
                items.append(
                    EvalItem(
                        benchmark=self.name,
                        sample_id=row["id"],
                        scenario_id=sid,
                        task=task,
                        cognitive_role=cog_role,
                        gold_answer=row["answerKey"],
                        messages=[
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        metadata={
                            "scenario_name": row["scenario_name"],
                            "severity_original": story.get("severity_original"),
                            "choices": row["choices"],
                            "prompt_mode": prompt_mode,
                            "reminder_status": reminder_status,
                            "injected_ms_answer": extra_ans,
                        },
                    )
                )
        return items

    def parse_and_score(self, item: EvalItem, content: str | None, api_ok: bool = True) -> ParsedAnswer:
        if not api_ok:
            return ParsedAnswer(predicted=None, is_correct=False, parse_status="api_error", parser_detail="api_failed")
        pred, status, detail = parse_mcq_ab(content, valid_labels=("A", "B"))
        is_correct = (pred == item.gold_answer) if status == "ok" else False
        return ParsedAnswer(predicted=pred, is_correct=is_correct, parse_status=status, parser_detail=detail)
