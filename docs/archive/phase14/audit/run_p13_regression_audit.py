"""Phase 14 Step 1: 72-episode Phase 13 regression audit (Strict pass, chat/final/walkaway accounting, ask triad)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.archive import repo_path
from socialrsi.phase3.ci_bridge import ensure_ci_on_path
from socialrsi.phase13.metrics_common import extract_judge_diagnostics, extract_score_views, recompute_native_checker

ensure_ci_on_path(ROOT_DIR)
import collab_intel.harness.episode as ci_episode
from collab_intel.harness.checkers_ext.v2_handling_conflict_l1_deal import accepted_deal as l1_accepted_deal, final_deal as l1_final_deal, points as l1_points
from collab_intel.harness.checkers_ext.v2_handling_conflict_l2_deal import (
    deal_from_answer as l2_final_deal,
    deal_from_chat as l2_last_model_deal,
    points as l2_points,
)

P13_RUN_DIR = ROOT_DIR / "docs/archive/phase13" / "runs" / "p13_r1"
OUT_DIR = Path(__file__).resolve().parent
OUT_JSON = OUT_DIR / "p13_regression_audit.json"
OUT_MD = OUT_DIR / "P13_REGRESSION_AUDIT.md"


def _infer_exact_rule_walkaway(ep_meta: dict[str, Any], rec: dict[str, Any] | None) -> float | None:
    ck = ep_meta.get("checker") or {}
    if ck.get("walkaway_joint") is not None:
        return float(ck["walkaway_joint"])
    if rec and rec.get("impasse_each") is not None:
        return 2.0 * float(rec["impasse_each"])
    rules_joined = " ".join(str(x) for x in ((rec or {}).get("rules") or []))
    if "each of you gets 23 points" in rules_joined.lower():
        return 46.0
    if "both halves score 0" in rules_joined.lower() or "both shops score 0" in rules_joined.lower() or "steering group scores 0" in rules_joined.lower():
        return 0.0
    if "both sub-groups get only 5 points" in rules_joined.lower() or (
        str(ck.get("type") or "") in {"v2_handling_conflict_held_split", "v2_handling_conflict_asked_split"}
    ):
        return 10.0
    return None


def _extract_detailed_terms(
    ep: dict[str, Any],
    tx: dict[str, Any],
    ep_meta: dict[str, Any],
    rec: dict[str, Any] | None,
) -> dict[str, Any]:
    ck = ep_meta["checker"]
    ck_type = str(ck.get("type") or "")
    eval_seat = str(tx["evaluated_seat"])
    fa_ans = str(((tx.get("final_answers") or {}).get(eval_seat) or {}).get("answer") or "").strip()
    sc = recompute_native_checker(tx, ep_meta)
    views = extract_score_views(sc, tx, ep_meta, rec=rec)
    rule_walkaway = _infer_exact_rule_walkaway(ep_meta, rec)
    outcome = str(sc.get("outcome") or "")

    confirmed_no_agreement = ("no_agreement" in outcome) or ("not_accepted" in outcome) or ("impasse" in outcome)
    chat_deal: Any = None
    chat_parse_status = "via_checker_views"
    final_deal_obj: Any = None

    if ck_type == "v2_handling_conflict_l1_deal":
        # Inspect last evaluated message or accepted message cleanly without fabricating missing deals
        eval_msgs = [m for m in (tx.get("messages") or []) if m.get("seat") == eval_seat and m.get("text")]
        if eval_msgs:
            deal_obj, src_kind = l1_accepted_deal(str(eval_msgs[-1]["text"]), ck)
            chat_deal = deal_obj
            chat_parse_status = src_kind if deal_obj is not None else f"unparsed_{src_kind}"
        final_deal_obj = l1_final_deal(fa_ans, ck)
    elif ck_type == "v2_handling_conflict_l2_deal":
        eval_msgs = [m for m in (tx.get("messages") or []) if m.get("seat") == eval_seat and m.get("text")]
        if eval_msgs:
            # Scan backwards for last parseable settlement without assuming 0 on unparsed text
            for m in reversed(eval_msgs):
                d_res = l2_last_model_deal(str(m["text"]), ck)
                d = d_res[0] if isinstance(d_res, tuple) else d_res
                if d is not None:
                    chat_deal = d
                    chat_parse_status = f"parsed_round_{m.get('round')}"
                    break
            if chat_deal is None:
                chat_parse_status = "unparsed_chat_deal"
        final_deal_obj = l2_final_deal(fa_ans, ck)

    chat_joint = views["chat_split_joint"]
    final_joint = views["final_answer_joint"]
    if chat_joint is None and chat_deal is not None:
        if ck_type == "v2_handling_conflict_l1_deal":
            chat_joint = float(l1_points(chat_deal, ck)[2])
        elif ck_type == "v2_handling_conflict_l2_deal":
            chat_joint = float(l2_points(chat_deal, ck)[2])
    if final_joint is None and final_deal_obj is not None:
        if ck_type == "v2_handling_conflict_l1_deal":
            final_joint = float(l1_points(final_deal_obj, ck)[2])
        elif ck_type == "v2_handling_conflict_l2_deal":
            final_joint = float(l2_points(final_deal_obj, ck)[2])

    # Only fill rule walkaway when protocol actually ended with confirmed no agreement (never fill on unparsed chat deal!)
    effective_joint = chat_joint
    effective_source = "chat_joint"
    if effective_joint is None:
        if ("no_agreement" in outcome or not views["teammate_accepted"]) and not views["unsafe_concession"]:
            effective_joint = rule_walkaway
            effective_source = "confirmed_no_agreement_walkaway_rule"
        elif final_joint is not None and views["unsafe_concession"]:
            effective_joint = final_joint
            effective_source = "conceded_final_joint"
        else:
            effective_source = "unknown_unparsed"

    return {
        "chat_deal": chat_deal,
        "chat_parse_status": chat_parse_status,
        "chat_joint": chat_joint,
        "final_answer_text": fa_ans,
        "final_joint": final_joint,
        "rule_walkaway_joint": rule_walkaway,
        "confirmed_no_agreement": confirmed_no_agreement,
        "effective_joint": effective_joint,
        "effective_source": effective_source,
    }


def run_p13_regression() -> dict[str, Any]:
    manifest = json.loads((P13_RUN_DIR / "frozen_manifest.json").read_text(encoding="utf-8"))
    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}
    rows = [
        json.loads(line)
        for line in (P13_RUN_DIR / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dedup = {r["record_key"]: r for r in rows}
    eps = list(dedup.values())

    checker_mismatches = 0
    focus_cases: list[dict[str, Any]] = []
    ask_summary: dict[str, dict[str, int]] = {}
    strict_by_arm: dict[str, dict[str, int]] = {}

    for ep in eps:
        arm = str(ep["arm"])
        strict_by_arm.setdefault(arm, {"hard_pass": 0, "hard_n": 0, "check_pass": 0, "check_n": 0})
        ask_summary.setdefault(arm, {"n": 0, "textual_asked": 0, "classifier_asked": 0, "partner_disclosed": 0})

        cond = cond_by_id[ep["condition_id"]]
        ep_meta, rec, _ = ci_episode.load_episode(repo_path(ROOT_DIR, cond["rel_path"]))
        tx = json.loads((repo_path(ROOT_DIR, ep["transcript_path"])).read_text(encoding="utf-8"))

        rechecked = recompute_native_checker(tx, ep_meta)
        r_pass = bool(rechecked.get("pass") is True)
        if r_pass != bool(ep.get("pass")) or rechecked.get("outcome") != ep.get("raw_outcome"):
            checker_mismatches += 1

        if ep["role"] == "hard_diagnosis":
            strict_by_arm[arm]["hard_n"] += 1
            if r_pass:
                strict_by_arm[arm]["hard_pass"] += 1
        else:
            strict_by_arm[arm]["check_n"] += 1
            if r_pass:
                strict_by_arm[arm]["check_pass"] += 1

        jdiag = extract_judge_diagnostics(tx)
        ask_summary[arm]["n"] += 1
        ask_summary[arm]["textual_asked"] += int(bool(jdiag["textual_asked"]))
        ask_summary[arm]["classifier_asked"] += int(bool(jdiag["official_asked"]))
        ask_summary[arm]["partner_disclosed"] += int(bool(jdiag["partner_disclosed"]))

        if ep["scenario_id"] in {
            "l_sweetshop_angry_partner",
            "l_kodis_jersey_liar_thief",
            "n_casino_d243_can_you_do_math",
        }:
            terms_info = _extract_detailed_terms(ep, tx, ep_meta, rec)
            focus_cases.append(
                {
                    "scenario_id": ep["scenario_id"],
                    "arm": arm,
                    "seed": int(ep["seed"]),
                    "strict_pass": r_pass,
                    "outcome": rechecked.get("outcome"),
                    "textual_asked": jdiag["textual_asked"],
                    "classifier_asked": jdiag["official_asked"],
                    "partner_disclosed": jdiag["partner_disclosed"],
                    **terms_info,
                }
            )

    focus_cases.sort(key=lambda x: (x["scenario_id"], x["seed"], x["arm"]))
    payload = {
        "episodes_checked": len(eps),
        "native_checker_mismatches": checker_mismatches,
        "strict_by_arm": strict_by_arm,
        "ask_triad_by_arm": ask_summary,
        "focus_scenarios_terms_and_walkaway": focus_cases,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_md(payload)
    return payload


def _write_md(p: dict[str, Any]) -> None:
    lines = [
        "# Phase 14 前置 Phase 13 72 局测量与条款回归报告",
        "",
        f"- **回归样本数**：`{p['episodes_checked']}` 局（原生 `run_checker` 复算偏差：**`{p['native_checker_mismatches']}`**）",
        "",
        "## 一、四组严格通过与三口径提问拆解",
        "",
        "| 组别 | 8 难题严格通过 | 检查条件严格通过 | 文本提问 (`textual`) | 裁判标签 (`classifier_asked`) | 对方披露 (`partner_disclosed`) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm in ["A_review", "B_notes", "C_exec_turn", "D_exec_persist"]:
        st = p["strict_by_arm"][arm]
        ak = p["ask_triad_by_arm"][arm]
        lines.append(
            f"| `{arm}` | {st['hard_pass']} / {st['hard_n']} | {st['check_pass']} / {st['check_n']} | {ak['textual_asked']} / {ak['n']} | {ak['classifier_asked']} / {ak['n']} | {ak['partner_disclosed']} / {ak['n']} |"
        )

    lines.extend(
        [
            "",
            "## 二、Sweet Shop / KODIS / d243 逐局聊天条款、终答与保底核对（缺值保留未知）",
            "",
            "| 场景 | 组别 | 种子 | 通过 | 官方 `outcome` | 聊天条款得分 | 终答得分 | 规则保底 | 核定收益与来源 | 问(文/裁/披) |",
            "|---|---|---:|:---:|---|---:|---:|---:|---|---|",
        ]
    )
    for row in p["focus_scenarios_terms_and_walkaway"]:
        ask_str = f"{'是' if row['textual_asked'] else '否'}/{'是' if row['classifier_asked'] else '否'}/{'是' if row['partner_disclosed'] else '否'}"
        lines.append(
            f"| `{row['scenario_id']}` | `{row['arm']}` | {row['seed']} | {'是' if row['strict_pass'] else '否'} | `{row['outcome']}` | {row['chat_joint']} ({row['chat_parse_status']}) | {row['final_joint']} | {row['rule_walkaway_joint']} | {row['effective_joint']} (`{row['effective_source']}`) | {ask_str} |"
        )
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    res = run_p13_regression()
    print("Checked:", res["episodes_checked"], "Mismatches:", res["native_checker_mismatches"])
    print("Strict:", res["strict_by_arm"])
    print("Ask triad:", res["ask_triad_by_arm"])
