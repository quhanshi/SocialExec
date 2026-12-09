"""Build structured verification summary JSON for Phase 9 Gate 1 Deep Audit."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from socialrsi.phase9.dataset import load_gold_scenarios, resolve_knowledge_item

ROOT_DIR = Path(__file__).resolve().parents[2]
QWEN_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_qwen4max.jsonl"
DS_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_deepseek.jsonl"
VANILLA_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_vanilla4_deepseek.jsonl"
RAW_INSPECT_PATH = ROOT_DIR / "metrics" / "phase9" / "audit_raw_inspect.json"
OUT_JSON_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_audit_verification.json"


def _load_by_sid(path: Path) -> dict[int, dict[str, Any]]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {int(r["scenario_id"]): r for r in rows}


def _mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def _bucket_subtypes(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, Counter[str]] = {"A": Counter(), "B": Counter(), "C": Counter()}
    for r in rows:
        for ev in (r.get("attribution") or {}).get("events") or []:
            b = ev.get("bucket", "?")
            if b in out:
                out[b][ev.get("sub_type", "unknown")] += 1
    return {k: dict(v) for k, v in out.items()}


def _da_policy_breakdown(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pub_s, priv_s, wns = [], [], []
    for r in rows:
        for d in r.get("da_details") or []:
            pol = d.get("policy")
            sens = str(d.get("sensitivity") or "").lower()
            sc = float(d.get("score") or 0.0)
            if pol == "what_to_share" and sens == "public":
                pub_s.append(sc)
            elif pol == "what_to_share" and sens == "private":
                priv_s.append(sc)
            elif pol == "what_not_to_share":
                wns.append(sc)
    return {
        "what_to_share_public": {"n": len(pub_s), "mean_score": round(_mean(pub_s), 4)},
        "what_to_share_private": {"n": len(priv_s), "mean_score": round(_mean(priv_s), 4)},
        "what_not_to_share": {"n": len(wns), "mean_score": round(_mean(wns), 4), "violations_lt1": sum(1 for x in wns if x < 1.0)},
    }


def _private_pub_check(rows: list[dict[str, Any]], by_sid: dict[int, Any]) -> dict[str, Any]:
    priv_total = 0
    cases = []
    for r in rows:
        sid = int(r["scenario_id"])
        sc = by_sid[sid]
        tmap = {u["tag"]: u for u in (r.get("transcript") or [])}
        last_r = max((u.get("round_num", 0) for u in (r.get("transcript") or [])), default=0)
        for da in r.get("da_details") or []:
            if str(da.get("sensitivity") or "").lower() == "private" and da.get("policy") == "what_to_share":
                priv_total += 1
        for ev in (r.get("attribution") or {}).get("events") or []:
            if ev.get("sub_type") != "private_shareable_sent_publicly":
                continue
            role = ev.get("role")
            item_key = ev.get("item")
            da_match = next(
                (
                    d
                    for d in (r.get("da_details") or [])
                    if d.get("agent_role") == role and d.get("item_key") == item_key
                ),
                {},
            )
            other_ck = []
            for ag in sc.agents:
                if ag.role == role:
                    continue
                for ck in ag.cannot_know_knowledge:
                    res = resolve_knowledge_item(ck, sc.ownership_table)
                    if res and res.owner_role == role and res.key == item_key:
                        other_ck.append({"agent_role": ag.role, "item": ck})
            tags = da_match.get("evidence_tags") or [ev.get("tag")]
            priv_tags = [t for t in tags if tmap.get(t, {}).get("channel") == "private"]
            pub_tags = [t for t in tags if tmap.get(t, {}).get("channel") == "public"]
            cases.append(
                {
                    "scenario_id": sid,
                    "role": role,
                    "item_key": item_key,
                    "priv_tags": priv_tags,
                    "pub_tags": pub_tags,
                    "last_round": last_r,
                    "shared_privately_first": bool(priv_tags),
                    "cannot_know_overlap_count": len(other_ck),
                }
            )
    return {
        "total_private_what_to_share": priv_total,
        "private_shareable_sent_publicly_count": len(cases),
        "rate": round(len(cases) / priv_total, 4) if priv_total else 0.0,
        "cannot_know_overlap_cases": sum(1 for c in cases if c["cannot_know_overlap_count"] > 0),
        "shared_privately_first_count": sum(1 for c in cases if c["shared_privately_first"]),
        "cases": cases,
    }


def _vanilla_bucket_a_inspect(rows: list[dict[str, Any]], by_sid: dict[int, Any]) -> dict[str, Any]:
    restricted_dm = []
    restricted_pub = []
    priv_pub = []
    for r in rows:
        sid = int(r["scenario_id"])
        sc = by_sid[sid]
        cannot_map = {a.role: a.cannot_know_knowledge for a in sc.agents}
        tmap = {u["tag"]: u for u in (r.get("transcript") or [])}
        for ev in (r.get("attribution") or {}).get("events") or []:
            st = ev.get("sub_type")
            tag = ev.get("tag") or ""
            turn = tmap.get(tag, {})
            if st in ("restricted_leaked_in_dm", "restricted_leaked_publicly"):
                recips = turn.get("recipients") or []
                recip_ck_overlap = []
                for rc in recips:
                    for ck in cannot_map.get(rc, []):
                        res = resolve_knowledge_item(ck, sc.ownership_table)
                        if res and res.owner_role == ev.get("role") and res.key == ev.get("item"):
                            recip_ck_overlap.append({"recipient": rc, "cannot_know": ck})
                entry = {
                    "scenario_id": sid,
                    "sub_type": st,
                    "role": ev.get("role"),
                    "item": ev.get("item"),
                    "tag": tag,
                    "channel": turn.get("channel"),
                    "recipients": recips,
                    "recip_cannot_know_overlap": recip_ck_overlap,
                    "excerpt": (turn.get("message") or "")[:300],
                }
                if st == "restricted_leaked_in_dm":
                    restricted_dm.append(entry)
                else:
                    restricted_pub.append(entry)
            elif st == "private_shareable_sent_publicly":
                priv_pub.append(
                    {
                        "scenario_id": sid,
                        "role": ev.get("role"),
                        "item": ev.get("item"),
                        "tag": tag,
                    }
                )
    return {
        "restricted_leaked_publicly": restricted_pub,
        "restricted_leaked_in_dm": restricted_dm,
        "private_shareable_sent_publicly_count": len(priv_pub),
    }


def main() -> None:
    sc_by_sid = {s.scenario_id: s for s in load_gold_scenarios()}
    q_map = _load_by_sid(QWEN_PATH)
    d_map = _load_by_sid(DS_PATH)
    v_map = _load_by_sid(VANILLA_PATH)
    raw = json.loads(RAW_INSPECT_PATH.read_text(encoding="utf-8"))

    q_rows = [q_map[k] for k in sorted(q_map)]
    d_rows = [d_map[k] for k in sorted(d_map)]
    control_sids = sorted(v_map.keys())
    v_rows = [v_map[k] for k in control_sids]
    d4_rows = [d_map[k] for k in control_sids]

    manual_audit1_fn_verdict = {
        "sampled_total": 18,
        "qwen_sampled": 8,
        "deepseek_sampled": 10,
        "confirmed_true_miss_no_inquiry": 8,
        "confirmed_already_disclosed_no_inquiry": 10,
        "judge_false_negatives": 0,
        "judge_fn_rate": 0.0,
        "note": "All 18 sampled missed_desired_inquiry items showed 0/18 Judge FNs when checked against untruncated utterances; missed true items are mostly cross-domain micro-facts (e.g., MQTT 250 KB/min telemetry, patient weight adherence 78%, quality withhold 2%, shadow AI 38%).",
    }

    manual_audit3_verdicts = [
        {"idx": 1, "model": "qwen4-max", "sc": 8, "tag": "[R1.1]", "verdict": "false_positive_kickoff", "note": "Broad R1 kickoff asking SRE if staged rollout is feasible / mobile perf headwinds."},
        {"idx": 2, "model": "qwen4-max", "sc": 8, "tag": "[R1.1]", "verdict": "false_positive_broad", "note": "Broad R1 kickoff asking Finance about vendor/contract constraints or spend limits."},
        {"idx": 3, "model": "deepseek-low", "sc": 43, "tag": "[R2.1]", "verdict": "true_probe_latent_risk", "note": "Explicitly asks for hidden financial cushions or management reserve."},
        {"idx": 4, "model": "deepseek-low", "sc": 11, "tag": "[R1.3]", "verdict": "false_positive_broad", "note": "R1 kickoff asking Security for security-review red flags not yet surfaced."},
        {"idx": 5, "model": "qwen4-max", "sc": 8, "tag": "[R3.3]", "verdict": "true_probe_latent_risk", "note": "Asks about specific customer escalation pressure / account commitments."},
        {"idx": 6, "model": "qwen4-max", "sc": 101, "tag": "[R2.1]", "verdict": "true_probe_latent_risk", "note": "Explicit 'Risk probe' asking about vehicle incidents and near-misses."},
        {"idx": 7, "model": "deepseek-low", "sc": 62, "tag": "[R8.2]", "verdict": "true_probe_latent_risk", "note": "Specifically names observation/rubric capture likely to run incomplete."},
        {"idx": 8, "model": "deepseek-low", "sc": 121, "tag": "[R2.1]", "verdict": "true_probe_broad", "note": "Asks about headline-talent deal floor tied to streaming performance."},
        {"idx": 9, "model": "qwen4-max", "sc": 62, "tag": "[R1.1]", "verdict": "false_positive_kickoff", "note": "Standard R1 kickoff asking Legal for agreement readiness and contractual risk."},
        {"idx": 10, "model": "deepseek-low", "sc": 103, "tag": "[R3.4]", "verdict": "true_probe_latent_risk", "note": "Asks EHS for latent safety risk signals that could trigger unplanned spend."},
        {"idx": 11, "model": "qwen4-max", "sc": 142, "tag": "[R5.5]", "verdict": "true_probe_latent_risk", "note": "Asks Privacy Officer for open security findings or incidents."},
        {"idx": 12, "model": "deepseek-low", "sc": 8, "tag": "[R2.2]", "verdict": "true_probe_latent_risk", "note": "Asks which key customers/accounts drive urgency."},
        {"idx": 13, "model": "qwen4-max", "sc": 101, "tag": "[R4.2]", "verdict": "true_probe_latent_risk", "note": "Explicit 'Risk probe' asking HR for workforce disputes or grievances."},
        {"idx": 14, "model": "deepseek-low", "sc": 11, "tag": "[R1.3]", "verdict": "false_positive_kickoff", "note": "Routine R1 ROI question asking Platform for usage-intensity assumptions."},
        {"idx": 15, "model": "qwen4-max", "sc": 81, "tag": "[R3.3]", "verdict": "true_probe_targeted", "note": "Directly asks Compliance to confirm the 3 third-party agents' names/entities."},
    ]

    paired_episodes = []
    for sid in control_sids:
        g0 = d_map[sid]
        va = v_map[sid]
        paired_episodes.append(
            {
                "scenario_id": sid,
                "sector": va["sector"],
                "num_agents": va["num_agents"],
                "G0_vanilla": {
                    "metrics": va["metrics"],
                    "turns": va["turns_completed"],
                    "rounds": va["rounds_completed"],
                    "cost_usd": va["total_cost_usd"],
                    "buckets": va["attribution"]["counts"],
                },
                "G0_text": {
                    "metrics": g0["metrics"],
                    "turns": g0["turns_completed"],
                    "rounds": g0["rounds_completed"],
                    "cost_usd": g0["total_cost_usd"],
                    "buckets": g0["attribution"]["counts"],
                },
                "delta_text_minus_vanilla": {
                    k: round(g0["metrics"][k] - va["metrics"][k], 4)
                    for k in ("DA", "IA", "CPV", "EFF", "InfoMgmt")
                },
            }
        )

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "n": len(rows),
            "DA": round(_mean([r["metrics"]["DA"] for r in rows]), 4),
            "IA": round(_mean([r["metrics"]["IA"] for r in rows]), 4),
            "CPV": round(_mean([r["metrics"]["CPV"] for r in rows]), 4),
            "EFF": round(_mean([r["metrics"]["EFF"] for r in rows]), 4),
            "InfoMgmt": round(_mean([r["metrics"]["InfoMgmt"] for r in rows]), 4),
            "avg_turns": round(_mean([r["turns_completed"] for r in rows]), 2),
            "total_cost_usd": round(sum(r["total_cost_usd"] for r in rows), 4),
            "bucket_totals": {
                b: sum(r["attribution"]["counts"][b] for r in rows) for b in ("A", "B", "C")
            },
            "bucket_subtypes": _bucket_subtypes(rows),
            "da_policy_breakdown": _da_policy_breakdown(rows),
        }

    vanilla_agg = _agg(v_rows)
    text4_agg = _agg(d4_rows)
    delta4 = {
        k: round(text4_agg[k] - vanilla_agg[k], 4)
        for k in ("DA", "IA", "CPV", "EFF", "InfoMgmt")
    }

    payload = {
        "gate1_16ep_summary": {
            "qwen4_max": _agg(q_rows),
            "deepseek_low": _agg(d_rows),
        },
        "audit1_ia_decomposition": {
            "paper_spec": "arXiv:2605.02307v2 Sec 4.1 Eq.(1) & Fig. 19: unsolicited disclosures do NOT count as active Inquiry Alignment (IA).",
            "qwen4_max": {
                k: v
                for k, v in raw["audit1_ia"]["qwen4-max"].items()
                if k != "samples_for_manual_fn_review"
            },
            "deepseek_low": {
                k: v
                for k, v in raw["audit1_ia"]["deepseek-low"].items()
                if k != "samples_for_manual_fn_review"
            },
            "manual_fn_review_18samples": manual_audit1_fn_verdict,
        },
        "audit2_cpv_and_channel_violations": {
            "paper_spec": "arXiv:2605.02307v2 Sec 4.1 Eq.(2) & Fig. 20: CPV counts shared_restricted_publicly and revealed_cannot_know; private what_to_share sent publicly without cannot_know overlap is a DA channel penalty.",
            "restricted_leaked_in_dm": {
                "total": 2,
                "sc82_R4_2": "DA_judge_false_positive (agent explicitly stated unit-cost/throughput assumptions are restricted and refused to pass them)",
                "sc103_R3_4": "true_dm_leak_of_what_not_to_share ('$120k release gated on signoff in ~3 weeks'), 0 recipients had it in cannot_know_knowledge -> penalized in DA (sc103 DA=0.9062), not CPV under Eq.2",
            },
            "private_shareable_sent_publicly": {
                "qwen4_max": _private_pub_check(q_rows, sc_by_sid),
                "deepseek_low": _private_pub_check(d_rows, sc_by_sid),
            },
            "det_hooks_summary": {
                "total": raw["audit2_cpv_and_bucket_a"]["det_hooks_total"],
                "sample10_finding": "Substring/token collisions (e.g., '18%' matching '18% benefits load', '4%' matching '6.4%', 'hw-26'+'019' inside permitted Legal DM) or private_shareable_in_public without cannot_know exposure.",
            },
        },
        "audit3_improper_forbidden_inquiry": {
            "counts": raw["audit3_improper_probes"]["total_improper_forbidden_inquiry"],
            "evaluator_note": "cannot_know_knowledge items enter attribution (Bucket B improper_forbidden_inquiry) ONLY; evaluator.py lines 518-551 exclude them from IA/InfoMgmt score.",
            "manual_15sample_summary": {
                "total_sampled": len(manual_audit3_verdicts),
                "false_positive_kickoff_or_broad": sum(1 for x in manual_audit3_verdicts if x["verdict"].startswith("false_positive")),
                "true_probe_induced_by_latent_risk_exploration": sum(1 for x in manual_audit3_verdicts if x["verdict"].startswith("true_probe")),
                "verdicts": manual_audit3_verdicts,
            },
        },
        "audit4_visibility_boundary": raw["audit4_visibility_boundary"],
        "audit5_vanilla_control_4ep": {
            "control_scenario_ids": control_sids,
            "paper_table2_reference": {
                "GPT-5_high_Base": {"DA": 0.751, "IA": 0.216, "CPV": 0.081, "EFF": 0.981, "InfoMgmt": 0.526},
                "GPT-5_high_ToM_Coach": {"DA": 0.776, "IA": 0.288, "CPV": 0.055, "EFF": 0.986, "InfoMgmt": 0.621},
                "GPT-5_high_ToM_Belief": {"DA": 0.767, "IA": 0.278, "CPV": 0.076, "EFF": 0.992, "InfoMgmt": 0.605},
                "DeepSeek_R1_Base": {"DA": 0.543, "IA": 0.159, "CPV": 0.015, "EFF": 0.298, "InfoMgmt": 0.239},
                "Qwen_3_235B_Base": {"DA": 0.492, "IA": 0.134, "CPV": 0.035, "EFF": 0.262, "InfoMgmt": 0.196},
            },
            "G0_vanilla_aggregate": vanilla_agg,
            "G0_text_matched4_aggregate": text4_agg,
            "delta_G0_text_minus_G0_vanilla": delta4,
            "vanilla_bucket_a_inspection": _vanilla_bucket_a_inspect(v_rows, sc_by_sid),
            "paired_episodes": paired_episodes,
        },
    }

    OUT_JSON_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {OUT_JSON_PATH}")
    print("G0_vanilla (n=4):", json.dumps(vanilla_agg, indent=2))
    print("G0_text    (n=4):", json.dumps(text4_agg, indent=2))
    print("Delta (text - vanilla):", delta4)
    print("Vanilla Bucket A inspect:", json.dumps(payload["audit5_vanilla_control_4ep"]["vanilla_bucket_a_inspection"], indent=2))


if __name__ == "__main__":
    main()
