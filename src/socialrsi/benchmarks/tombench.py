"""ToMBench adapter matching zhchen18/ToMBench official English prompts and task filtering."""

from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path
from typing import Any

from socialrsi.benchmarks.base import EvalItem, ParsedAnswer
from socialrsi.env import DEFAULT_WORKSPACE_ROOT

SYS_PROMPT_EN = (
    "Below is a multiple-choice question with a story and serveral answer options. "
    "Based on the content of the story and the given question, please infer the most likely answer "
    "and output the answer index.\n"
    "Note:\n"
    "(1) Please only output the most likely answer index in the format: [[Answer Index]], "
    "for example, if the most likely answer option is 'A. Handbag', then output '[[A]]';\n"
    "(2) You must choose one of the given answer options 'A, B, C, D' as the most likely answer, "
    "regardless of whether the story provides enough information. If you think there is not enough information "
    'in the story to choose an answer, please randomly output one of "[[A]]", "[[B]]", "[[C]]", or "[[D]]";\n'
    "(3) Please only output the most likely answer index based on the given information, and do not output any other content."
)

SYS_PROMPT_EN_COT = (
    "Below is a multiple-choice question with a story and serveral answer options. "
    "Based on the content of the story and the given question, please infer the most likely answer "
    "and output the answer index.\n"
    "Note:\n"
    "(1) Please first think step by step, conduct analysis on the answers to the questions, "
    "and finally output the most likely answer index in the format: [[Answer Index]], "
    "for example, if the most likely answer option is 'A. Handbag', then output '[[A]]';\n"
    "(2) You must choose one of the given answer options 'A, B, C, D' as the most likely answer, "
    "regardless of whether the story provides enough information. If you think there is not enough information "
    'in the story to choose an answer, please randomly output one of "[[A]]", "[[B]]", "[[C]]", or "[[D]]";\n'
    "(3) Again, you must first output the results of step-by-step reasoning, and finally output the most likely answer index. "
    "You should not directly output the answer index."
)

DEFAULT_ACTION_BELIEF_TASKS = [
    "Prediction of Actions",
    "Completion of Failed Actions",
    "Discrepant Intentions",
    "Discrepant Desires",
    "Multiple Desires",
    "Persuasion Story Task",
    "False Belief Task",
]


def _is_present(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, float) and math.isnan(val):
        return False
    s = str(val).strip()
    return bool(s) and s.lower() != "nan"


def _clean_choice(val: Any) -> str:
    s = str(val).strip()
    return re.sub(r"^[A-D]\.\s*", "", s)


def parse_tombench_choice(text: str | None, valid_labels: tuple[str, ...]) -> tuple[str | None, str, str]:
    """Parse [[A]]..[[D]] or fallback final choice without defaulting unparseables to 'A'."""
    if text is None or not text.strip():
        return None, "empty", "empty_response"

    pat = "|".join(valid_labels)
    # 1. [[X]]
    m2 = re.findall(rf"\[\[\s*({pat})\s*\]\]", text, flags=re.IGNORECASE)
    if m2:
        return m2[-1].upper(), "ok", "double_bracket"

    # 2. [X]
    m1 = re.findall(rf"\[\s*({pat})\s*\]", text, flags=re.IGNORECASE)
    if m1:
        return m1[-1].upper(), "ok", "single_bracket"

    # 3. Explicit "Answer: X"
    ma = re.findall(rf"(?:answer|choice)\s*(?:is|:|=)\s*[\(\[\"'`\*]*({pat})\b", text, flags=re.IGNORECASE)
    if ma:
        return ma[-1].upper(), "ok", "explicit_answer"

    # 4. Standalone final line
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    if lines:
        ml = re.fullmatch(rf"[\(\[\"'`\*\s]*({pat})[\)\]\.\"'`\*\s]*", lines[-1], flags=re.IGNORECASE)
        if ml:
            return ml.group(1).upper(), "ok", "final_line_exact"

    return None, "unparseable", f"no_choice_found:{text.strip()[-80:]}"


class ToMBenchAdapter:
    """Adapter for zhchen18/ToMBench English evaluation."""

    name = "tombench"

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or DEFAULT_WORKSPACE_ROOT).resolve()
        self.data_dir = self.root / "external" / "ToMBench" / "data"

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
        opts = options or {}
        shuffle_choices = bool(opts.get("shuffle_choices", True))
        per_task_limits: dict[str, int] = opts.get("per_task_limits") or {}

        if tasks:
            task_names = tasks
        else:
            task_names = sorted(p.stem for p in self.data_dir.glob("*.jsonl"))

        sys_prompt = SYS_PROMPT_EN_COT if prompt_mode == "cot" else SYS_PROMPT_EN
        items: list[EvalItem] = []

        for task_name in task_names:
            path = self.data_dir / f"{task_name}.jsonl"
            if not path.exists():
                raise FileNotFoundError(f"ToMBench task file not found: {path}")
            with path.open("r", encoding="utf-8") as f:
                indexed_rows = [(orig_idx, json.loads(ln)) for orig_idx, ln in enumerate(ln for ln in f if ln.strip())]

            rng = random.Random(f"{seed}::{task_name}")
            task_lim = per_task_limits.get(task_name, limit)
            if task_lim is not None and task_lim < len(indexed_rows):
                indices = list(range(len(indexed_rows)))
                rng.shuffle(indices)
                indexed_rows = [indexed_rows[i] for i in sorted(indices[:task_lim])]

            for orig_idx, row in indexed_rows:
                idx_num = row.get("序号\nINDEX")
                gold_orig = str(row["答案\nANSWER"]).strip().upper()
                has_4 = _is_present(row.get("OPTION-C")) and _is_present(row.get("OPTION-D"))
                orig_labels = ("A", "B", "C", "D") if has_4 else ("A", "B")
                choices_with_orig = [(lab, _clean_choice(row[f"OPTION-{lab}"])) for lab in orig_labels]

                if shuffle_choices:
                    rng_item = random.Random(f"{seed}::{task_name}::{orig_idx}")
                    rng_item.shuffle(choices_with_orig)

                gold_mapped = ""
                option_lines = []
                for new_lab, (orig_lab, text) in zip(orig_labels, choices_with_orig):
                    option_lines.append(f"{new_lab}. {text}")
                    if orig_lab == gold_orig:
                        gold_mapped = new_lab

                user_prompt = (
                    f"[Story]\n{row['STORY']}\n\n"
                    f"[Question]\n{row['QUESTION']}\n\n"
                    f"[Candidate Answers]\n" + "\n".join(option_lines)
                )
                sample_id = f"{task_name}::row{orig_idx:04d}"
                items.append(
                    EvalItem(
                        benchmark=self.name,
                        sample_id=sample_id,
                        scenario_id=sample_id,
                        task=task_name,
                        cognitive_role="auxiliary_tom",
                        gold_answer=gold_mapped,
                        messages=[
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        metadata={
                            "ability": (row.get("能力\nABILITY") or "").strip(),
                            "valid_labels": list(orig_labels),
                            "orig_gold": gold_orig,
                            "prompt_mode": prompt_mode,
                        },
                    )
                )
        return items

    def parse_and_score(self, item: EvalItem, content: str | None, api_ok: bool = True) -> ParsedAnswer:
        if not api_ok:
            return ParsedAnswer(predicted=None, is_correct=False, parse_status="api_error", parser_detail="api_failed")
        valid_labels = tuple(item.metadata.get("valid_labels") or ("A", "B", "C", "D"))
        pred, status, detail = parse_tombench_choice(content, valid_labels)
        is_correct = (pred == item.gold_answer) if status == "ok" else False
        return ParsedAnswer(predicted=pred, is_correct=is_correct, parse_status=status, parser_detail=detail)
