"""Read the frozen Phase 14 five-arm supplement and print an offline report."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import yaml

from socialrsi.archive import repo_path
from socialrsi.phase13.metrics_common import recompute_native_checker


ROOT = Path(__file__).resolve().parents[4]
HISTORICAL_RUN = "p14_r3"
SUPPLEMENT_RUN = "stage1_text22_v1"
ARMS = ("G0_text", "B_notes", "D_exec", "E_tools", "F_full")
CONTRASTS = (("B_notes", "G0_text"), ("D_exec", "B_notes"), ("F_full", "D_exec"))
STRATA = {
    "transfer": ("迁移", frozenset({"transfer_info", "transfer_team"}), 12, 4),
    "old_hard": ("旧难题", frozenset({"old_hard_s2"}), 8, 8),
    "checks": ("检查条件", frozenset({"check_cond"}), 2, 2),
}
PAIR_FIELDS = (
    "condition_id", "scenario_id", "mother_scenario_id", "dimension", "skill_family",
    "version", "role", "analysis_group",
)
USAGE_ROLES = {"evaluated": "被测席", "partner": "伙伴", "judge": "裁判"}
REVIEW_FIELDS = ("calls", "prompt_tokens", "completion_tokens", "reasoning_tokens")

Row = dict[str, Any]
Pair = tuple[str, int]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _read_jsonl(path: Path) -> list[Row]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _conditions(manifest: Row, stage_names: tuple[str, ...], arms: tuple[str, ...]) -> dict[Pair, Row]:
    by_id = {condition["condition_id"]: condition for condition in manifest["conditions"]}
    if len(by_id) != len(manifest["conditions"]) or set(manifest["arms"]) != set(arms):
        raise ValueError("Unexpected frozen conditions or arms")
    pairs = {}
    for stage in stage_names:
        for item in manifest["stages"][stage]["items"]:
            key = (item["condition_id"], item["seed"])
            condition = by_id[key[0]]
            if key in pairs or Counter(item["shuffled_arms"]) != Counter(arms) or key[1] not in condition["seeds"]:
                raise ValueError(f"Invalid frozen pair {key} in {stage}")
            pairs[key] = condition
    if set(pairs) != {(cid, seed) for cid, condition in by_id.items() for seed in condition["seeds"]}:
        raise ValueError("Frozen blocks do not cover exactly the listed condition seeds")
    return pairs


def _validate_manifest_pairing(historical: Row, supplement: Row) -> dict[Pair, Row]:
    historical_pairs = _conditions(historical, ("smoke16", "remaining72"), ARMS[1:])
    supplement_pairs = _conditions(supplement, ("stage1_text22",), ARMS[:1])
    if supplement_pairs != historical_pairs:
        raise ValueError("Frozen supplement conditions differ from p14_r3")
    if len(historical_pairs) != sum(expected_pairs for _, _, expected_pairs, _ in STRATA.values()):
        raise ValueError("Frozen manifests must have exactly 22 condition and seed pairs")
    for field in ("model", "reasoning_effort", "partner_config", "judge_config", "skills"):
        if supplement[field] != historical[field]:
            raise ValueError(f"Frozen supplement differs on {field}")
    return historical_pairs


def _index_episodes(
    rows: list[Row], run_id: str, manifest: Row, conditions: dict[Pair, Row], arms: tuple[str, ...],
) -> dict[tuple[Pair, str], Row]:
    indexed = {}
    stages = {
        (item["condition_id"], item["seed"]): stage_name
        for stage_name, stage in manifest["stages"].items()
        for item in stage.get("items", ())
    }
    for row in rows:
        if row.get("error"):
            raise ValueError(f"Failed episode in {run_id}: {row.get('record_key')}")
        key = (row["condition_id"], row["seed"])
        arm = row["arm"]
        identity = (key, arm)
        if key not in conditions or arm not in arms or identity in indexed:
            raise ValueError(f"Unexpected or duplicate episode {run_id} {identity}")
        condition = conditions[key]
        for field in PAIR_FIELDS:
            if row[field] != condition[field]:
                raise ValueError(f"Episode metadata mismatch for {run_id} {identity} on {field}")
        for field in ("model", "reasoning_effort"):
            if row[field] != manifest[field]:
                raise ValueError(f"Episode setting mismatch for {run_id} {identity} on {field}")
        record_key = f"p14::{arm}::{row['model']}::{row['scenario_id']}::{row['version']}::seed{row['seed']}"
        if row["record_key"] != record_key or row["run_id"] != run_id:
            raise ValueError(f"Invalid episode record {run_id} {identity}")
        if row["stage_group"] != stages[key]:
            raise ValueError(f"Episode stage mismatch for {record_key}")
        if type(row["pass"]) is not bool or row["score_views"]["official_strict_pass"] is not row["pass"]:
            raise ValueError(f"Invalid strict result for {record_key}")
        if row["outer_rounds"] != len(row["turns_trace"]):
            raise ValueError(f"Unexpected evaluated turn count for {record_key}")
        indexed[identity] = row
    missing = {(key, arm) for key in conditions for arm in arms} - indexed.keys()
    if missing:
        raise ValueError(f"Missing episodes in {run_id}: {sorted(missing)}")
    return indexed


def _validate_checkers(root: Path, conditions: dict[Pair, Row], rows: dict[tuple[Pair, str], Row]) -> dict[str, Row]:
    specifications = {}
    for condition in conditions.values():
        cid = condition["condition_id"]
        if cid in specifications:
            continue
        episode_path = repo_path(root, condition["rel_path"]) / "episode.yaml"
        meta = yaml.safe_load(episode_path.read_text(encoding="utf-8-sig"))
        encoded = json.dumps(meta["checker"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        specifications[cid] = (meta, hashlib.sha256(encoded.encode("utf-8")).hexdigest())

    for (pair, arm), row in rows.items():
        meta, digest = specifications[pair[0]]
        if arm == "G0_text" and row.get("checker_sha256") != digest:
            raise ValueError(f"Frozen checker mismatch for {row['record_key']}")
        tx_path = (repo_path(root, row["transcript_path"])).resolve()
        run_dir = root / "docs/archive/phase14" / "runs" / row["run_id"]
        if not tx_path.is_relative_to(run_dir.resolve()):
            raise ValueError(f"Unexpected transcript path for {row['record_key']}")
        tx = _read_json(tx_path)
        expected = (meta["id"], row["version"], row["seed"], row["model"])
        actual = (tx["episode"], tx["version"], tx["seed"], tx["evaluated_model"])
        if actual != expected:
            raise ValueError(f"Transcript identity mismatch for {row['record_key']}")
        native = recompute_native_checker(tx, meta)
        fields = ("pass", "score", "outcome")
        recorded = {"pass": row["pass"], "score": row["score_raw"]["score"], "outcome": row["raw_outcome"]}
        if any(native[field] != recorded[field] or tx["score"][field] != recorded[field] for field in fields):
            raise ValueError(f"Native checker replay mismatch for {row['record_key']}")

    return {cid: {"type": meta["checker"]["type"], "sha256": digest} for cid, (meta, digest) in specifications.items()}


def _index_usage(rows: list[Row], episodes: list[Row], manifest: Row) -> dict[str, list[tuple[str, Row]]]:
    by_key = {row["record_key"]: row for row in episodes}
    by_model = {
        manifest["model"]: "evaluated",
        manifest["partner_config"]["alias"]: "partner",
        manifest["judge_config"]["alias"]: "judge",
    }
    usage = defaultdict(list)
    seen_ids = set()
    for row in rows:
        key = row["record_key"]
        episode = by_key.get(key)
        role = by_model.get(row["model"])
        if not episode or role is None or any(row[field] != episode[field] for field in ("run_id", "arm")):
            raise ValueError(f"Unattributed usage for {key}")
        request_id = row.get("request_id")
        if request_id:
            if request_id in seen_ids:
                raise ValueError(f"Duplicate usage request ID for {key}")
            seen_ids.add(request_id)
        if role in {"partner", "judge"} and row["extra_body"]["reasoning_effort"] != manifest[f"{role}_config"]["reasoning_effort"]:
            raise ValueError(f"Unexpected {role} reasoning setting for {key}")
        usage[key].append((role, row))

    for key, episode in by_key.items():
        if not any(role == "evaluated" for role, _ in usage[key]):
            raise ValueError(f"Evaluated usage missing for {key}")
        logged = sum(Decimal(str(row["cost_usd"])) for _, row in usage[key])
        reported = Decimal(str(episode["per_episode_usage_log_cost_usd"]))
        if abs(logged - reported) > Decimal("0.00000051"):
            raise ValueError(f"Run and episode usage amounts disagree for {key}")
    return dict(usage)


def _role_totals(rows: list[Row]) -> Row:
    usages = [row["usage"] for row in rows]
    reasoning = [value["reasoning_tokens"] for value in usages if value.get("reasoning_tokens") is not None]
    return {
        "requests": len(rows),
        "cost_usd": float(sum(Decimal(str(row["cost_usd"])) for row in rows)),
        "input_tokens": sum(value.get("prompt_tokens", value.get("input_tokens")) for value in usages),
        "output_tokens": sum(value.get("completion_tokens", value.get("output_tokens")) for value in usages),
        "reasoning_tokens": sum(reasoning) if len(reasoning) == len(usages) else None,
    }


def _review(rows: list[Row], arm: str) -> Row:
    turns = [turn for row in rows for turn in row["turns_trace"]]
    tool_events = [event for turn in turns for event in turn["tool_events"] if event["tool"] == "check_draft"]
    text = None
    if arm == "G0_text":
        text = {field: 0 for field in REVIEW_FIELDS}
        for turn in turns:
            for field in REVIEW_FIELDS:
                value = turn[f"text_review_{field}"]
                if type(value) is not int or value < 0:
                    raise ValueError(f"Invalid text review metric {field}")
                text[field] += value
            if turn["text_review_reasoning_tokens"] > turn["text_review_completion_tokens"]:
                raise ValueError("Text review reasoning exceeds completion tokens")
        text.update(opportunities=len(turns), turns_with_call=sum(turn["text_review_calls"] > 0 for turn in turns))
    return {
        "evaluated_turns": len(turns),
        "text_review": text,
        "check_draft": {
            "opportunities": len(turns) if arm in {"E_tools", "F_full"} else 0,
            "calls": len(tool_events),
            "seen_before_submit": sum(event.get("result_seen_before_submit") is True for event in tool_events),
        },
    }


def _paired(pairs: list[Pair], rows: dict[tuple[Pair, str], Row], target: str, reference: str) -> Row:
    labels = {(True, False): "fix", (False, True): "regression", (True, True): "both_pass", (False, False): "both_fail"}
    cases: dict[str, list[Pair]] = {status: [] for status in labels.values()}
    by_mother = defaultdict(list)
    for pair in pairs:
        right, left = rows[(pair, target)], rows[(pair, reference)]
        outcome = (right["pass"], left["pass"])
        cases[labels[outcome]].append(pair)
        by_mother[right["mother_scenario_id"]].append(int(outcome[0]) - int(outcome[1]))
    raw = Fraction(len(cases["fix"]) - len(cases["regression"]), len(pairs))
    mother_deltas = {mother: Fraction(sum(deltas), len(deltas)) for mother, deltas in by_mother.items()}
    equal_weighted = sum(mother_deltas.values()) / len(mother_deltas)
    return {
        "target": target,
        "reference": reference,
        "pairs": len(pairs),
        "counts": {status: len(items) for status, items in cases.items()},
        "cases": cases,
        "raw_delta_exact": str(raw),
        "mother_equal_delta_exact": str(equal_weighted),
        "mother_deltas_exact": {mother: str(delta) for mother, delta in mother_deltas.items()},
    }


def _summarize(conditions: dict[Pair, Row], rows: dict[tuple[Pair, str], Row], usage: dict[str, list[tuple[str, Row]]]) -> Row:
    strata = {}
    for key, (label, groups, expected_pairs, expected_mothers) in STRATA.items():
        pairs = sorted(pair for pair, condition in conditions.items() if condition["analysis_group"] in groups)
        mother_ids = {conditions[pair]["mother_scenario_id"] for pair in pairs}
        if len(pairs) != expected_pairs or len(mother_ids) != expected_mothers:
            raise ValueError(f"Unexpected stratum coverage for {key}")
        arms = {}
        for arm in ARMS:
            arm_rows = [rows[(pair, arm)] for pair in pairs]
            role_usage = defaultdict(list)
            passes_by_mother = defaultdict(list)
            for episode in arm_rows:
                passes_by_mother[episode["mother_scenario_id"]].append(episode["pass"])
                for role, request in usage[episode["record_key"]]:
                    role_usage[role].append(request)
            wins = sum(sum(passes) for passes in passes_by_mother.values())
            mother_rates = [Fraction(sum(passes), len(passes)) for passes in passes_by_mother.values()]
            arms[arm] = {
                "wins": wins,
                "losses": len(arm_rows) - wins,
                "mother_equal_pass_rate_exact": str(sum(mother_rates) / len(mother_rates)),
                "usage": {role: _role_totals(role_usage[role]) for role in USAGE_ROLES},
                **_review(arm_rows, arm),
            }
        deltas = [_paired(pairs, rows, target, reference) for target, reference in CONTRASTS]
        strata[key] = {"label": label, "pairs": len(pairs), "mother_count": len(mother_ids), "arms": arms, "contrasts": deltas}
    return strata


def analyze(root: Path = ROOT) -> Row:
    runs = root / "docs/archive/phase14" / "runs"
    historical_dir = runs / HISTORICAL_RUN
    supplement_dir = runs / SUPPLEMENT_RUN
    historical = _read_json(historical_dir / "frozen_manifest.json")
    supplement = _read_json(supplement_dir / "frozen_manifest.json")
    conditions = _validate_manifest_pairing(historical, supplement)
    row_index, usage = {}, {}
    for run_dir, manifest, arms in ((historical_dir, historical, ARMS[1:]), (supplement_dir, supplement, ARMS[:1])):
        episodes = _read_jsonl(run_dir / "episodes.jsonl")
        row_index.update(_index_episodes(episodes, run_dir.name, manifest, conditions, arms))
        usage.update(_index_usage(_read_jsonl(run_dir / "ci_usage.jsonl"), episodes, manifest))
    checkers = _validate_checkers(root, conditions, row_index)
    strata = _summarize(conditions, row_index, usage)
    return {
        "new_run": SUPPLEMENT_RUN,
        "historical_run": HISTORICAL_RUN,
        "model": historical["model"],
        "reasoning_effort": historical["reasoning_effort"],
        "ci_role_aliases": {role: historical[f"{role}_config"]["alias"] for role in ("partner", "judge")},
        "native_checker_recomputed": len(row_index),
        "condition_checkers": checkers,
        "strata": strata,
    }


def _delta(exact: str) -> str:
    value = Fraction(exact)
    return "0" if value == 0 else f"{100 * float(value):+.2f} 个百分点（`{value}`）"


def _cell(value: int | None) -> str:
    return "未记录" if value is None else f"{value:,}"


def render_markdown(result: Row) -> str:
    lines = [
        "# Phase 14 第一阶段五臂补测",
        "",
        f"`G0_text` 的 22 局来自 `{result['new_run']}`。B、D、E、F 的 88 局来自历史批次 `{result['historical_run']}`。"
        f"被测模型为 `{result['model']}`，推理档为 `{result['reasoning_effort']}`。"
        f"原生 CI checker 用保存的记录离线复算 {result['native_checker_recomputed']} 局。",
        "",
        "按冻结的母场景、条件、变体和种子配对。胜负来自原生严格通过。"
        "原始差值按配对计数。母场景等权指标先算每个母场景的通过率或差值，再对母场景平均。括号保留精确分数。"
        "跨批次的 B − G0 是历史对照，可能包含批次效应。",
        "",
        "## 严格胜负与配对差",
    ]
    for stratum in result["strata"].values():
        lines.extend([
            "", f"### {stratum['label']}（{stratum['pairs']} 个配对，{stratum['mother_count']} 个母场景）", "",
            "| 组别 | 胜 | 负 | 母场景等权通过率 |",
            "|---|---:|---:|---:|",
        ])
        for arm, row in stratum["arms"].items():
            rate = Fraction(row["mother_equal_pass_rate_exact"])
            lines.append(f"| {arm} | {row['wins']} | {row['losses']} | {float(rate):.2%}（`{rate}`） |")
        lines.extend([
            "",
            "| 配对 | 修复 | 回退 | 同胜 | 同负 | 原始差 | 母场景等权差 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ])
        for row in stratum["contrasts"]:
            counts = row["counts"]
            target, reference = row["target"].split("_")[0], row["reference"].split("_")[0]
            lines.append(
                f"| {target} − {reference} | {counts['fix']} | {counts['regression']} | {counts['both_pass']} | "
                f"{counts['both_fail']} | {_delta(row['raw_delta_exact'])} | {_delta(row['mother_equal_delta_exact'])} |"
            )

    aliases = result["ci_role_aliases"]
    lines.extend([
        "", "## 调用费用与 token", "",
        f"费用取自各批次的 `ci_usage.jsonl`。伙伴以 `{aliases['partner']}` 归属，裁判以 "
        f"`{aliases['judge']}` 归属，金额采用 CI 对这些别名的估算费率。被测席费用包括发言与终答请求，"
        "历史批次沿用原日志，G0 在提供方返回费用时记该费用，否则沿用 CI 估算。"
        "输出 token 保留原日志口径。伙伴与裁判的日志未独立记录推理 token。", "",
        "| 分层 | 组别 | 角色 | 请求数 | 费用 USD | 输入 token | 输出 token | 推理 token |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ])
    for stratum in result["strata"].values():
        for arm, info in stratum["arms"].items():
            for role, row in info["usage"].items():
                lines.append(
                    f"| {stratum['label']} | {arm} | {USAGE_ROLES[role]} | {row['requests']} | {row['cost_usd']:.6f} | "
                    f"{_cell(row['input_tokens'])} | {_cell(row['output_tokens'])} | {_cell(row['reasoning_tokens'])} |"
                )

    lines.extend([
        "", "## 草稿复核与工具核查", "",
        "G0 每个实测发言回合提供一次生成候选草稿的机会，表中的调用和 token 统计这一步。"
        "后续 `submit_message` 请求会提示模型检查并酌情修改已有草稿，再提交正式发言。其用量已计入被测席总账。"
        "生成草稿的完成 token 包含推理 token。"
        "历史四臂没有同口径的文本复核记录。`check_draft` 是 E、F 的可选本地工具，相关模型请求已计入被测席费用。", "",
        "| 分层 | 组别 | 被测回合 | 草稿生成机会 | 草稿生成调用 | 输入 token | 完成 token | 推理 token | `check_draft` 机会 | 工具调用 | 提交前见到结果 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for stratum in result["strata"].values():
        for arm, info in stratum["arms"].items():
            review = info["text_review"] or {}
            tool = info["check_draft"]
            text_cells = " | ".join(_cell(review.get(field)) for field in ("opportunities", *REVIEW_FIELDS))
            lines.append(
                f"| {stratum['label']} | {arm} | {info['evaluated_turns']} | {text_cells} | "
                f"{tool['opportunities']} | {tool['calls']} | {tool['seen_before_submit']} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Project root containing docs/archive/phase14/runs.")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()
    result = analyze(args.root.resolve())
    sys.stdout.reconfigure(encoding="utf-8")
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
