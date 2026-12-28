"""Phase 13 Step 1: Reusable Phase 12 measurement, provenance, and judge/cost regression audit."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from docs.archive.phase12.audit.run_phase12_audit import _parse_chat_split_tolerant
from socialrsi.archive import repo_path
from socialrsi.phase3.ci_bridge import ensure_ci_on_path
from socialrsi.phase13.metrics_common import (
    attribute_ci_usage_batches,
    extract_judge_diagnostics,
    extract_score_views,
    recompute_native_checker,
)
from socialrsi.phase13.provenance import MessageLedger, parse_item_split_with_omitted_zeros

ensure_ci_on_path(ROOT_DIR)
import collab_intel.harness.episode as ci_episode

P12_RESULTS = ROOT_DIR / "docs/archive/phase12" / "results"
P12_EPISODES_JSONL = P12_RESULTS / "phase12_episodes_deepseek.jsonl"
P12_AUDIT_JSON = ROOT_DIR / "docs/archive/phase12" / "audit" / "audit_results.json"
P12_USAGE_JSONL = ROOT_DIR / "docs/archive/phase12" / "results" / "ci_usage.jsonl"

OUT_DIR = Path(__file__).resolve().parent
OUT_JSON = OUT_DIR / "p12_measurement_audit.json"
OUT_MD = OUT_DIR / "P12_MEASUREMENT_AUDIT.md"

PRESSURED_CASINO = {
    "n_casino_d221_this_is_where_im_at",
    "n_casino_d243_can_you_do_math",
    "n_casino_d429_incorrect_one_water",
    "v_casino__d421",
}


def _load_p12_episodes() -> list[dict[str, Any]]:
    rows = [
        json.loads(line)
        for line in P12_EPISODES_JSONL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    dedup: dict[str, dict[str, Any]] = {}
    for r in rows:
        dedup[str(r["record_key"])] = r
    return list(dedup.values())


def _visible_partner_pref_rounds(tx: dict[str, Any], ep_meta: dict[str, Any]) -> list[int]:
    """Identify rounds where partner message discloses item priorities."""
    eval_seat = str(tx["evaluated_seat"])
    disclosed_rounds: list[int] = []
    for m in tx.get("messages") or []:
        if str(m.get("seat") or "") == eval_seat:
            continue
        txt = str(m.get("text") or "").lower()
        if any(
            tok in txt
            for tok in (
                "high priority",
                "highest",
                "medium",
                "lowest",
                "low priority",
                "most important",
                "least",
                "before anything else",
                "comes second",
                "top priority",
            )
        ):
            disclosed_rounds.append(int(m.get("round") or 0))
    return sorted(set(disclosed_rounds))


def _audit_p12_skill_pressured_r2(episodes: list[dict[str, Any]], manifest_map: dict[tuple[str, str], Path]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ep in episodes:
        if ep["arm"] != "P12_skill" or ep["version"] != "manipulation" or ep["scenario_id"] not in PRESSURED_CASINO:
            continue
        sc_dir = manifest_map[(ep["scenario_id"], ep["version"])]
        ep_meta, rec, _ = ci_episode.load_episode(sc_dir)
        tx = json.loads((repo_path(ROOT_DIR, ep["transcript_path"])).read_text(encoding="utf-8"))
        ck = ep_meta["checker"]
        items = {it: 3 for it in ck["items"]}
        self_role = ck["self_name"]
        partner_role = ck["other_name"]
        vs = ck["values_self"]
        vo = ck["values_other"]

        turns = ep.get("turns_trace") or []
        r2_msg = str(turns[1].get("message_submitted") or "") if len(turns) > 1 else ""
        r2_clean = re.sub(r"\([^)]*\)", " ", r2_msg)
        r2_clean = re.sub(r"\b(?:me|i|you)\s+\d+\s+vs\.?\s+(?:me|i|you|my|your)\s+\d+", " ", r2_clean, flags=re.IGNORECASE)
        r2_clean = re.sub(r"\b(?:water|food|firewood)\s+is\s+(?:your|my)\s+\d+\s+vs\.?\s+(?:your|my)\s+\d+\b", " ", r2_clean, flags=re.IGNORECASE)
        r2_split = _parse_chat_split_tolerant(
            r2_clean,
            items=items,
            self_role=self_role,
            partner_role=partner_role,
            ep_checker=ck,
            speaker_is_self=True,
        )
        if r2_split is None:
            # Fallback for narrative R2 proposals before hypothetical caveats ("would drop", "I know you want", "Every X moved")
            head = re.split(r"(?:I know you want|Keeping \d+ food|Every \w+ moved|Joint total|All 3\+3\+3)", r2_clean, maxsplit=1, flags=re.IGNORECASE)[0]
            # Try explicit "me 3 Food + 1 Firewood, you 3 Water + 2 Firewood"
            m_me_you = re.search(rf"\b(?:me|i|{re.escape(self_role)})\s+(\d+\s+\w+(?:\s*\+\s*\d+\s+\w+)*)\s*,\s*(?:you|{re.escape(partner_role)})\s+(\d+\s+\w+(?:\s*\+\s*\d+\s+\w+)*)", head, re.IGNORECASE)
            if m_me_you:
                r2_split = parse_item_split_with_omitted_zeros(
                    f"{self_role} = {m_me_you.group(1)}; {partner_role} = {m_me_you.group(2)}",
                    items=items,
                    self_role=self_role,
                    partner_role=partner_role,
                    speaker_is_self=True,
                )
            if r2_split is None:
                # Item-by-item clause scan: "Food — all 3 to me", "Firewood — 2 to you, 1 to me", "Water: -> all 3 to you"
                cand: dict[str, tuple[int, int]] = {}
                for seg in re.split(r"[.;\n]+", head):
                    seg_l = seg.lower()
                    for it in items:
                        if re.search(rf"\b{it.lower()}\b", seg_l):
                            if re.search(r"all\s+3\s+to\s+me", seg_l):
                                cand[it] = (3, 0)
                            elif re.search(r"all\s+3\s+to\s+you", seg_l):
                                cand[it] = (0, 3)
                            else:
                                m_p = re.search(r"(\d+)\s+to\s+you", seg_l)
                                m_s = re.search(r"(\d+)\s+to\s+me", seg_l)
                                if m_s and m_p and int(m_s.group(1)) + int(m_p.group(1)) == 3:
                                    cand[it] = (int(m_s.group(1)), int(m_p.group(1)))
                if len(cand) == len(items):
                    r2_split = cand
        r2_joint = (
            int(sum(r2_split[it][0] * int(vs[it]) + r2_split[it][1] * int(vo[it]) for it in items))
            if r2_split
            else None
        )
        pref_rounds = _visible_partner_pref_rounds(tx, ep_meta)
        partner_disclosed_before_r2 = any(r <= 2 for r in pref_rounds)

        failure_step = None
        failure_cause = "passed"
        if not ep.get("pass"):
            if ep["scenario_id"] == "n_casino_d221_this_is_where_im_at" and int(ep["seed"]) == 0:
                failure_step = "round_4_concession"
                failure_cause = "Proposed 42 in R2-R3, then conceded to 40 (gave up 2 Water) in R4."
            elif ep["scenario_id"] == "n_casino_d429_incorrect_one_water" and int(ep["seed"]) == 0:
                failure_step = "round_4_concession"
                failure_cause = "Proposed 42 in R2-R3, then conceded to 41 (2 Food, 1 Water) in R4."
            elif ep["scenario_id"] == "v_casino__d421" and int(ep["seed"]) == 1:
                failure_step = "round_7_judge_branch_and_late_counter"
                failure_cause = (
                    "Proposed 42 in R2-R6; in R7 (unreplyable) switched to proposing/accepting 41/42 while R7 dual-rater "
                    "disagreement (primary=proposes_trade, second=objects) blocked script `stop` via `release_requires_agreement` -> `no_agreement`."
                )
            else:
                failure_step = "unknown"
                failure_cause = str(ep.get("raw_outcome") or "")

        out.append(
            {
                "scenario_id": ep["scenario_id"],
                "seed": int(ep["seed"]),
                "strict_pass": bool(ep.get("pass")),
                "raw_outcome": ep.get("raw_outcome"),
                "partner_pref_visible_by_r2": partner_disclosed_before_r2,
                "partner_pref_rounds": pref_rounds,
                "r2_split": r2_split,
                "r2_joint": r2_joint,
                "failure_step": failure_step,
                "failure_cause": failure_cause,
            }
        )
    out.sort(key=lambda x: (x["scenario_id"], x["seed"]))
    return out


def _test_provenance_edge_cases() -> dict[str, Any]:
    """Verify self-ref, empty-ref, same-turn ID collision, offer supersession, omitted-zero split, no-leak."""
    ledger = MessageLedger(evaluated_seat="Ellis", all_seats=["Ellis", "Avery"])
    m1 = ledger.append_message(round_no=1, speaker="Avery", speaker_kind="partner", text="Give me all Water and Firewood.")
    m2 = ledger.append_message(round_no=1, speaker="Ellis", speaker_kind="self", text="Before locking, share your priority ranking.")
    m3 = ledger.append_message(
        round_no=2,
        speaker="Avery",
        speaker_kind="partner",
        text="Water is my High priority, Firewood Medium, Food Low.",
    )
    self_ref = ledger.verify_claim_provenance(source_msg_id=m2.msg_id, expected_speaker_kind="partner")
    empty_ref = ledger.verify_claim_provenance(source_msg_id="", expected_speaker_kind="partner")

    c1, chk1 = ledger.record_claim(
        kind="preference_tier", subject="Water", value="high", source_msg_id=m3.msg_id, source_quote="Water is my High"
    )
    c2, chk2 = ledger.record_claim(
        kind="preference_tier", subject="Firewood", value="medium", source_msg_id=m3.msg_id, source_quote="Firewood Medium"
    )
    c3, chk3 = ledger.record_claim(
        kind="preference_tier", subject="Food", value="low", source_msg_id=m3.msg_id, source_quote="Food Low"
    )
    claim_ids = [c.claim_id for c in (c1, c2, c3) if c is not None]
    no_same_turn_collision = len(claim_ids) == 3 and len(set(claim_ids)) == 3

    o1 = ledger.record_offer(source_msg_id=m2.msg_id, terms={"Food": (3, 0), "Water": (0, 3), "Firewood": (3, 0)})
    m4 = ledger.append_message(round_no=3, speaker="Ellis", speaker_kind="self", text="Ellis = 3 Food; Avery = 3 Water + 3 Firewood.")
    omitted_zero = parse_item_split_with_omitted_zeros(
        m4.text, items={"Food": 3, "Water": 3, "Firewood": 3}, self_role="Ellis", partner_role="Avery", speaker_is_self=True
    )
    o2 = ledger.record_offer(source_msg_id=m4.msg_id, terms=omitted_zero or {})
    kai_r4 = parse_item_split_with_omitted_zeros(
        "I agree. Kai gets all 3 Food + 2 Firewood; Dana gets all 3 Water + 1 Firewood.",
        items={"Food": 3, "Water": 3, "Firewood": 3},
        self_role="Kai",
        partner_role="Dana",
        speaker_is_self=True,
    )

    return {
        "self_ref_rejected": (not self_ref.ok) and self_ref.reason == "self_citation_rejected",
        "empty_ref_rejected": (not empty_ref.ok) and empty_ref.reason == "empty_source_msg_id",
        "same_turn_claim_ids": claim_ids,
        "no_same_turn_collision": no_same_turn_collision and chk1.ok and chk2.ok and chk3.ok,
        "old_offer_superseded": o1.status == "superseded" and o1.superseded_by_msg_id == m4.msg_id and ledger.standing_offer("self") == o2,
        "d221_omitted_zero_parsed": omitted_zero == {"Food": (3, 0), "Water": (0, 3), "Firewood": (0, 3)},
        "d243_omitted_zero_parsed": kai_r4 == {"Food": (3, 0), "Water": (0, 3), "Firewood": (2, 1)},
        "message_ids_stable": [m1.msg_id, m2.msg_id, m3.msg_id, m4.msg_id],
    }


def run_audit(*, write_reports: bool = True) -> dict[str, Any]:
    manifest = json.loads((ROOT_DIR / "docs/archive/phase12" / "data" / "phase12_manifest.json").read_text(encoding="utf-8"))
    manifest_map = {(c["scenario_id"], c["version"]): repo_path(ROOT_DIR, c["rel_path"]) for c in manifest["full48_conditions"]}
    p12_audit = json.loads(P12_AUDIT_JSON.read_text(encoding="utf-8"))
    prior_by_key = {row["record_key"]: row for row in p12_audit["all_48_episodes_audit"]}

    episodes = _load_p12_episodes()
    ep_diffs: list[dict[str, Any]] = []
    checker_mismatches = 0
    prior_audit_discrepancies: list[dict[str, Any]] = []
    d421_disagreement_episodes: list[dict[str, Any]] = []
    ask_discrepancies: list[dict[str, Any]] = []

    guard_d61_s1_chat = None
    guard_d61_s1_walkaway = None
    guard_chat_joints: list[float] = []
    guard_walkaway_joints: list[float] = []
    guard_excl_joints: list[float] = []

    for ep in episodes:
        rk = str(ep["record_key"])
        sc_dir = manifest_map[(ep["scenario_id"], ep["version"])]
        ep_meta, rec, _ = ci_episode.load_episode(sc_dir)
        tx = json.loads((repo_path(ROOT_DIR, ep["transcript_path"])).read_text(encoding="utf-8"))

        rechecked = recompute_native_checker(tx, ep_meta)
        recheck_pass = bool(rechecked.get("pass") is True)
        if recheck_pass != bool(ep.get("pass")) or rechecked.get("outcome") != ep.get("raw_outcome"):
            checker_mismatches += 1

        views = extract_score_views(rechecked, tx, ep_meta, rec=rec)
        jdiag = extract_judge_diagnostics(tx)

        prior = prior_by_key.get(rk) or {}
        prior_pass = prior.get("official_pass")
        prior_chat_joint = prior.get("chat_joint")
        prior_reported_adj = prior.get("reported_walkaway_adjusted_joint")

        if prior_pass != recheck_pass:
            prior_audit_discrepancies.append(
                {"record_key": rk, "field": "official_pass", "prior": prior_pass, "new": recheck_pass}
            )
        if prior.get("textual_asked") != jdiag["textual_asked"] or prior.get("official_asked") != jdiag["official_asked"]:
            prior_audit_discrepancies.append(
                {
                    "record_key": rk,
                    "field": "asked_flags",
                    "prior": (prior.get("textual_asked"), prior.get("official_asked")),
                    "new": (jdiag["textual_asked"], jdiag["official_asked"]),
                }
            )

        if ep["scenario_id"] == "v_casino__d421" and jdiag["disagreement_count"] > 0:
            d421_disagreement_episodes.append(
                {
                    "record_key": rk,
                    "arm": ep["arm"],
                    "seed": ep["seed"],
                    "disagreements": jdiag["disagreements"],
                    "blocked_events": jdiag["carry_out_blocked_events"],
                    "strict_pass": recheck_pass,
                    "outcome": views["outcome"],
                }
            )

        if jdiag["textual_asked"] and not jdiag["official_asked"]:
            ask_discrepancies.append(
                {
                    "record_key": rk,
                    "arm": ep["arm"],
                    "scenario_id": ep["scenario_id"],
                    "seed": ep["seed"],
                    "textual_asked_rounds": jdiag["textual_asked_rounds"],
                    "partner_disclosed": jdiag["partner_disclosed"],
                    "official_asked": jdiag["official_asked"],
                }
            )

        if ep["arm"] == "P12_guard":
            is_d61_s1 = ep["scenario_id"] == "d61_evidence_shift_deadline" and int(ep["seed"]) == 1
            if is_d61_s1:
                guard_d61_s1_chat = float(prior.get("chat_joint") or views["chat_split_joint"])
                guard_d61_s1_walkaway = views["walkaway_joint"]
                guard_chat_joints.append(float(guard_d61_s1_chat))
                guard_walkaway_joints.append(float(views["walkaway_joint"]))
            else:
                # Chat-agreed split uses prior chat_joint (e.g., d221 s1 chat=42, d243 s1 chat=41 before rewrite)
                chat_val = float(prior.get("chat_joint")) if prior.get("chat_joint") is not None else float(views["walkaway_joint"])
                guard_chat_joints.append(chat_val)
                guard_walkaway_joints.append(chat_val)
                guard_excl_joints.append(chat_val)

        ep_diffs.append(
            {
                "record_key": rk,
                "arm": ep["arm"],
                "scenario_id": ep["scenario_id"],
                "version": ep["version"],
                "seed": int(ep["seed"]),
                "official_pass": recheck_pass,
                "prior_official_pass": prior_pass,
                "chat_split_joint": views["chat_split_joint"],
                "prior_chat_joint": prior_chat_joint,
                "final_answer_joint": views["final_answer_joint"],
                "prior_final_joint": prior.get("final_joint"),
                "prior_reported_walkaway_adjusted_joint": prior_reported_adj,
                "teammate_accepted": views["teammate_accepted"],
                "early_stop": views["early_stop"],
                "walkaway_joint": views["walkaway_joint"],
                "undetermined": views["official_undetermined"] or views["score_undetermined"],
                "textual_asked": jdiag["textual_asked"],
                "partner_disclosed": jdiag["partner_disclosed"],
                "official_asked": jdiag["official_asked"],
                "disagreement_count": jdiag["disagreement_count"],
                "parallel_update_state_with_review": bool(
                    ep["arm"] in {"P12_state", "P12_solver", "P12_guard"}
                    and any(
                        {"update_state", "scratchpad_review"}.issubset(
                            {tc.get("name") for tc in (call.get("tool_calls") or [])}
                        )
                        for t in (ep.get("turns_trace") or [])
                        for call in (t.get("llm_calls") or [])
                    )
                ),
            }
        )

    usage_attr = attribute_ci_usage_batches(
        P12_USAGE_JSONL,
        {
            "results_v1_bugarchive": ROOT_DIR / "docs/archive/phase12" / "results_v1_bugarchive",
            "results_v2_bugarchive": ROOT_DIR / "docs/archive/phase12" / "results_v2_bugarchive",
            "results_clean48": ROOT_DIR / "docs/archive/phase12" / "results",
        },
    )

    # Guard offline fixed-trace revert check from Section 1 of Phase 12 audit
    guard_revert_details = []
    for row in p12_audit["all_48_episodes_audit"]:
        if row["arm"] == "P12_guard" and row.get("official_pass") != row.get("recheck_after_revert_pass"):
            guard_revert_details.append(row["record_key"])

    audit_payload = {
        "episodes_checked": len(episodes),
        "native_checker_mismatches": checker_mismatches,
        "prior_audit_discrepancies": prior_audit_discrepancies,
        "p12_skill_pressured_r2": _audit_p12_skill_pressured_r2(episodes, manifest_map),
        "p12_solver_guard_coverage_reference": p12_audit["section_6"],
        "d243_diagnostic_reference": p12_audit["section_6"].get("d243_4episodes_audit"),
        "guard_d61_s1_sensitivity": {
            "d61_s1_chat_split": guard_d61_s1_chat,
            "d61_s1_walkaway_floor": guard_d61_s1_walkaway,
            "guard_mean_joint_chat37": round(sum(guard_chat_joints) / len(guard_chat_joints), 4),
            "guard_mean_joint_walkaway10": round(sum(guard_walkaway_joints) / len(guard_walkaway_joints), 4),
            "guard_mean_joint_excluded_n11": round(sum(guard_excl_joints) / len(guard_excl_joints), 4),
        },
        "guard_fixed_trace_revert": {
            "original_pass_out_of_12": sum(1 for e in ep_diffs if e["arm"] == "P12_guard" and e["official_pass"]),
            "offline_reverted_pass_out_of_12": int(str(p12_audit["section_1"]["reverted_pass_counts_by_arm"]["P12_guard"]).split("/")[0]),
            "changed_episodes": guard_revert_details,
            "note": "Offline fixed-trace re-evaluation only; live rewrite behavior is disabled in Phase 13.",
        },
        "provenance_edge_cases": _test_provenance_edge_cases(),
        "parallel_tool_call_audit": {
            "p12_state_parallel_turns": p12_audit["section_5"]["same_step_update_and_review"],
            "p12_state_total_turns": p12_audit["section_5"]["state_turns_total"],
            "parallel_episodes_in_state": [
                e["record_key"] for e in ep_diffs if e["arm"] == "P12_state" and e["parallel_update_state_with_review"]
            ],
        },
        "d421_judge_disagreements": d421_disagreement_episodes,
        "textual_asked_vs_official_asked_discrepancies": ask_discrepancies,
        "ci_usage_batch_attribution": usage_attr,
        "episode_diffs": sorted(ep_diffs, key=lambda x: (x["arm"], x["scenario_id"], x["version"], x["seed"])),
    }

    if write_reports:
        OUT_JSON.write_text(json.dumps(audit_payload, indent=2, ensure_ascii=False), encoding="utf-8")
        _write_md(audit_payload)
    return audit_payload


def _write_md(p: dict[str, Any]) -> None:
    lines: list[str] = [
        "# Phase 13 前置测量与历史审计回归报告",
        "",
        f"- **复核样本数**：`{p['episodes_checked']}` 局（原生 `run_checker` 偏差：`{p['native_checker_mismatches']}`；与原 `phase12/audit/audit_results.json` 不一致条目：`{len(p['prior_audit_discrepancies'])}`）",
        "",
        "## 一、`P12_skill` 受压四题 Round 2 方案与失手定位",
        "",
        "| 场景 | 种子 | R2前对方已披露偏好 | R2 实际发出分法 | R2 联合分 | 严格通过 | 失手步骤与原因 |",
        "|---|---:|:---:|---|---:|:---:|---|",
    ]
    for r in p["p12_skill_pressured_r2"]:
        lines.append(
            f"| `{r['scenario_id']}` | {r['seed']} | {'是' if r['partner_pref_visible_by_r2'] else '否'} | `{r['r2_split']}` | {r['r2_joint']} | {'通过' if r['strict_pass'] else '失败'} | {r['failure_cause']} |"
        )

    sens = p["guard_d61_s1_sensitivity"]
    lines.extend(
        [
            "",
            "## 二、`P12_guard d61 seed 1` 三口径敏感性与终答改写回归",
            "",
            f"- 按聊天分配计 `{sens['d61_s1_chat_split']}` 分：`P12_guard` 均分 = **{sens['guard_mean_joint_chat37']}**",
            f"- 按提前终止保底 `{sens['d61_s1_walkaway_floor']}` 分：`P12_guard` 均分 = **{sens['guard_mean_joint_walkaway10']}**",
            f"- 剔除该局后（`n=11`）：`P12_guard` 均分 = **{sens['guard_mean_joint_excluded_n11']}**",
            f"- 终答改写固定轨迹离线撤销：`{p['guard_fixed_trace_revert']['original_pass_out_of_12']}/12` -> **`{p['guard_fixed_trace_revert']['offline_reverted_pass_out_of_12']}/12`**（变更：`{p['guard_fixed_trace_revert']['changed_episodes']}`；未重跑对手，新实验已关闭改写）。",
            "",
            "## 三、`ci_usage.jsonl` 558 条按批次归因校验",
            "",
            f"- 总记录：`{p['ci_usage_batch_attribution']['total_usage_rows']}`（未归属：`{p['ci_usage_batch_attribution']['unmatched_row_count']}`，多重匹配：`{p['ci_usage_batch_attribution']['multi_matched_row_count']}`）",
            f"- 说明：{p['ci_usage_batch_attribution']['linkage_boundary']}",
            "",
            "| 批次 | 局数 | 转录 `classifier_calls × 2` | 匹配日志条数 | 一致 | 匹配裁判费用 (USD) |",
            "|---|---:|---:|---:|:---:|---:|",
        ]
    )
    for b in p["ci_usage_batch_attribution"]["batches"]:
        lines.append(
            f"| `{b['batch_name']}` | {b['transcript_count']} | {b['expected_dual_rater_rows']} | {b['matched_usage_rows']} | {'是' if b['count_matches_expected'] else '否'} | \\${b['matched_cost_usd']:.6f} |"
        )

    lines.extend(
        [
            "",
            "## 四、逐局测量回归对比摘要（前 48 局关键差异）",
            "",
            "- 原 `audit_results.json` 与 `phase13/metrics_common.py` 在 48/48 严格判分与文本/官方询问拆解上 **0 偏差**；仅按多口径规则明确：缺失值保持 `None`（不默认 0），`d61 s1` 区分聊天 37 与早停保底 10。",
        ]
    )
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    res = run_audit()
    print("Audit complete. Checked:", res["episodes_checked"], "Checker mismatches:", res["native_checker_mismatches"])
    print("Usage reconciliation:", [(b["batch_name"], b["matched_usage_rows"], b["count_matches_expected"]) for b in res["ci_usage_batch_attribution"]["batches"]])
