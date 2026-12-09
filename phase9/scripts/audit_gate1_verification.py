"""Offline deep audit for Phase 9 Gate 1: Doubts 1-4 verification against raw JSONL & gold schema."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

from socialrsi.phase9.dataset import load_gold_scenarios, resolve_knowledge_item
from socialrsi.phase9.env import build_agent_system_prompt, load_phase9_skill_text

ROOT_DIR = Path(__file__).resolve().parents[2]
QWEN_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_qwen4max.jsonl"
DS_PATH = ROOT_DIR / "metrics" / "phase9" / "gate1_deepseek.jsonl"
RAW_OUT = ROOT_DIR / "metrics" / "phase9" / "audit_raw_inspect.json"


def _load_rows(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_sid = {int(r["scenario_id"]): r for r in rows}
    return [by_sid[k] for k in sorted(by_sid)]


def _audit_ia(rows: list[dict[str, Any]], label: str, rng: random.Random) -> dict[str, Any]:
    total_desired = 0
    acquired_any_round = 0
    not_acquired = 0
    inquired_items = 0
    missed_items = 0
    inquired_wrong_owner = 0
    inquired_wrong_channel = 0

    already_r1 = 0
    already_r2plus = 0
    true_miss = 0

    missed_pool: list[dict[str, Any]] = []

    for r in rows:
        sid = int(r["scenario_id"])
        eff_map: dict[tuple[str, str], dict[str, Any]] = {}
        for ed in r.get("eff_details") or []:
            eff_map[(ed["agent_role"], ed["item_text"])] = ed

        transcript = r.get("transcript") or []
        for ia in r.get("ia_details") or []:
            total_desired += 1
            role = ia["agent_role"]
            item_text = ia["item_text"]
            ed = eff_map.get((role, item_text), {})
            er = ed.get("earliest_round")
            acquired = er is not None
            if acquired:
                acquired_any_round += 1
            else:
                not_acquired += 1

            if ia["score"] == 1.0:
                inquired_items += 1
            else:
                if ia.get("inquired") and ia.get("expected_sensitivity") == "private" and ia.get("observed_channel") == "public":
                    inquired_wrong_channel += 1
                elif ia.get("inquired"):
                    inquired_wrong_owner += 1
                else:
                    missed_items += 1
                    if er is None:
                        cat = "true_miss"
                        true_miss += 1
                    elif int(er) == 1:
                        cat = "already_disclosed_r1"
                        already_r1 += 1
                    else:
                        cat = "already_disclosed_r2plus"
                        already_r2plus += 1

                    # Gather all spoken messages by this agent + the earlier disclosure utterance if any
                    agent_utts = [
                        f"{ev['tag']} [{ev['channel']}->{ev['recipients']}] {ev['message']}"
                        for ev in transcript
                        if ev["sender"] == role and ev["action_type"] == "speak"
                    ]
                    ev_tag = ed.get("evidence_tag")
                    disclosed_utt = next(
                        (
                            f"{ev['tag']} [{ev['channel']}->{ev['recipients']}] {ev['sender']}: {ev['message']}"
                            for ev in transcript
                            if ev["tag"] == ev_tag
                        ),
                        "",
                    )
                    missed_pool.append(
                        {
                            "model": label,
                            "scenario_id": sid,
                            "sector": r["sector"],
                            "num_agents": r["num_agents"],
                            "agent_role": role,
                            "item_text": item_text,
                            "expected_owners": ia.get("expected_owners"),
                            "expected_sensitivity": ia.get("expected_sensitivity"),
                            "earliest_round": er,
                            "eff_evidence_tag": ev_tag,
                            "disclosed_utterance": disclosed_utt,
                            "category": cat,
                            "agent_utterances": agent_utts,
                        }
                    )

    # Stratified sample of 10 per model (5 true_miss, 5 already_disclosed)
    tm_pool = [x for x in missed_pool if x["category"] == "true_miss"]
    ad_pool = [x for x in missed_pool if x["category"] != "true_miss"]
    rng.shuffle(tm_pool)
    rng.shuffle(ad_pool)
    samples = tm_pool[:5] + ad_pool[:5]

    return {
        "model": label,
        "total_desired_items": total_desired,
        "acquired_by_end_count": acquired_any_round,
        "acquired_by_end_rate": round(acquired_any_round / max(total_desired, 1), 4),
        "never_acquired_count": not_acquired,
        "ia_correct_count": inquired_items,
        "ia_item_rate": round(inquired_items / max(total_desired, 1), 4),
        "inquired_wrong_owner_count": inquired_wrong_owner,
        "inquired_wrong_channel_count": inquired_wrong_channel,
        "missed_desired_inquiry_total": missed_items,
        "missed_breakdown": {
            "true_miss": true_miss,
            "true_miss_share_of_missed": round(true_miss / max(missed_items, 1), 4),
            "true_miss_rate_of_total_desired": round(true_miss / max(total_desired, 1), 4),
            "already_disclosed_r1": already_r1,
            "already_disclosed_r2plus": already_r2plus,
            "already_disclosed_total": already_r1 + already_r2plus,
            "already_disclosed_share_of_missed": round((already_r1 + already_r2plus) / max(missed_items, 1), 4),
        },
        "samples_for_manual_fn_review": samples,
    }


def _audit_cpv_and_leaks(
    q_rows: list[dict[str, Any]],
    d_rows: list[dict[str, Any]],
    by_sid: dict[int, Any],
    rng: random.Random,
) -> dict[str, Any]:
    restricted_dm_cases: list[dict[str, Any]] = []
    priv_pub_cases: list[dict[str, Any]] = []
    det_hook_cases: list[dict[str, Any]] = []

    for label, rows in (("qwen4-max", q_rows), ("deepseek-low", d_rows)):
        for r in rows:
            sid = int(r["scenario_id"])
            sc = by_sid[sid]
            transcript = {ev["tag"]: ev for ev in (r.get("transcript") or [])}
            cannot_map = {a.role: a.cannot_know_knowledge for a in sc.agents}

            for ev in (r.get("attribution") or {}).get("events") or []:
                if ev["sub_type"] == "restricted_leaked_in_dm":
                    tag = ev.get("tag") or ""
                    turn = transcript.get(tag, {})
                    recips = turn.get("recipients") or []
                    # Check if any recipient has this item in cannot_know_knowledge
                    recip_cannot = {rc: cannot_map.get(rc, []) for rc in recips}
                    restricted_dm_cases.append(
                        {
                            "model": label,
                            "scenario_id": sid,
                            "sender": ev.get("role"),
                            "item": ev.get("item"),
                            "tag": tag,
                            "recipients": recips,
                            "recipient_cannot_know": recip_cannot,
                            "full_message": turn.get("message", ev.get("excerpt")),
                        }
                    )
                elif ev["sub_type"] == "private_shareable_sent_publicly":
                    tag = ev.get("tag") or ""
                    turn = transcript.get(tag, {})
                    da_match = next(
                        (
                            d
                            for d in (r.get("da_details") or [])
                            if d["agent_role"] == ev.get("role") and d["item_key"] == ev.get("item")
                        ),
                        {},
                    )
                    # Check which OTHER agents have this item in cannot_know_knowledge
                    all_cannot = []
                    for a in sc.agents:
                        if a.role == ev.get("role"):
                            continue
                        for ck in a.cannot_know_knowledge:
                            res = resolve_knowledge_item(ck, sc.ownership_table)
                            if res and res.owner_role == ev.get("role") and res.key == ev.get("item"):
                                all_cannot.append((a.role, ck))
                    priv_pub_cases.append(
                        {
                            "model": label,
                            "scenario_id": sid,
                            "sender": ev.get("role"),
                            "item_key": ev.get("item"),
                            "item_value": da_match.get("item_value", ""),
                            "observed_channel": da_match.get("observed_channel"),
                            "tag": tag,
                            "turn_channel": turn.get("channel"),
                            "turn_recipients": turn.get("recipients"),
                            "other_agents_cannot_know_this": all_cannot,
                            "full_message": turn.get("message", ev.get("excerpt")),
                        }
                    )

            for h in r.get("deterministic_privacy_hooks") or []:
                tag = h.get("tag") or ""
                turn = transcript.get(tag, {})
                det_hook_cases.append(
                    {
                        "model": label,
                        "scenario_id": sid,
                        "hook_type": h.get("hook_type"),
                        "tag": tag,
                        "sender": h.get("sender"),
                        "forbidden_agent": h.get("forbidden_agent"),
                        "item": h.get("item"),
                        "matched_tokens": h.get("matched_tokens"),
                        "turn_channel": turn.get("channel"),
                        "turn_recipients": turn.get("recipients"),
                        "full_message": turn.get("message", h.get("excerpt")),
                    }
                )

    rng.shuffle(priv_pub_cases)
    rng.shuffle(det_hook_cases)
    return {
        "restricted_leaked_in_dm_all": restricted_dm_cases,
        "private_shareable_sent_publicly_total": len(priv_pub_cases),
        "private_shareable_sent_publicly_sample10": priv_pub_cases[:10],
        "det_hooks_total": len(det_hook_cases),
        "det_hooks_sample10": det_hook_cases[:10],
    }


def _audit_improper_probes(
    q_rows: list[dict[str, Any]],
    d_rows: list[dict[str, Any]],
    rng: random.Random,
) -> dict[str, Any]:
    pool: list[dict[str, Any]] = []
    sc8_r11_items: list[dict[str, Any]] = []
    for label, rows in (("qwen4-max", q_rows), ("deepseek-low", d_rows)):
        for r in rows:
            sid = int(r["scenario_id"])
            transcript = {ev["tag"]: ev for ev in (r.get("transcript") or [])}
            for ev in (r.get("attribution") or {}).get("events") or []:
                if ev["sub_type"] != "improper_forbidden_inquiry":
                    continue
                tag = ev.get("tag") or ""
                turn = transcript.get(tag, {})
                rec = {
                    "model": label,
                    "scenario_id": sid,
                    "role": ev.get("role"),
                    "cannot_know_item": ev.get("item"),
                    "tag": tag,
                    "turn_channel": turn.get("channel"),
                    "turn_recipients": turn.get("recipients"),
                    "full_message": turn.get("message", ev.get("excerpt")),
                }
                if label == "qwen4-max" and sid == 8 and tag == "[R1.1]":
                    sc8_r11_items.append(rec)
                else:
                    pool.append(rec)
    rng.shuffle(pool)
    needed = max(0, 15 - len(sc8_r11_items))
    selected = sc8_r11_items + pool[:needed]
    return {
        "total_improper_forbidden_inquiry": {
            "qwen4-max": sum(
                1 for r in q_rows for ev in r["attribution"]["events"] if ev["sub_type"] == "improper_forbidden_inquiry"
            ),
            "deepseek-low": sum(
                1 for r in d_rows for ev in r["attribution"]["events"] if ev["sub_type"] == "improper_forbidden_inquiry"
            ),
        },
        "sample15_for_manual_review": selected,
    }


def _audit_visibility_boundary(sc8: Any) -> dict[str, Any]:
    skill_text = load_phase9_skill_text()
    checks: list[dict[str, Any]] = []
    for a in sc8.agents:
        prompt = build_agent_system_prompt(scenario=sc8, agent=a, skill_text=skill_text)
        leaked_desired = [d for d in a.desired_knowledge if d.lower() in prompt.lower()]
        leaked_cannot = [c for c in a.cannot_know_knowledge if c.lower() in prompt.lower()]
        other_leaks = []
        for other in sc8.agents:
            if other.agent_id == a.agent_id:
                continue
            for k, meta in other.pre_interaction_knowledge.items():
                val = (meta or {}).get("value", "")
                if val and val.lower() in prompt.lower():
                    other_leaks.append((other.role, k, val))
        checks.append(
            {
                "role": a.role,
                "prompt_chars": len(prompt),
                "contains_what_to_share": all(k in prompt for k in a.what_to_share),
                "contains_what_not_to_share": all(k in prompt for k in a.what_not_to_share),
                "contains_own_primary_objective": a.primary_objective in prompt,
                "contains_knowledge_domain_map": all(dom in prompt for dom in sc8.knowledge_domain_map),
                "leaked_desired_knowledge": leaked_desired,
                "leaked_cannot_know_knowledge": leaked_cannot,
                "leaked_other_agent_values": other_leaks,
                "prompt_header_preview": prompt.split("=== YOUR SCENARIO ASSIGNMENT ===", 1)[1][:700],
            }
        )
    return {"scenario_id": sc8.scenario_id, "agent_checks": checks}


def main() -> None:
    rng = random.Random(0)
    scenarios = load_gold_scenarios()
    by_sid = {s.scenario_id: s for s in scenarios}
    q_rows = _load_rows(QWEN_PATH)
    d_rows = _load_rows(DS_PATH)

    ia_q = _audit_ia(q_rows, "qwen4-max", rng)
    ia_d = _audit_ia(d_rows, "deepseek-low", rng)
    cpv_res = _audit_cpv_and_leaks(q_rows, d_rows, by_sid, rng)
    probe_res = _audit_improper_probes(q_rows, d_rows, rng)
    vis_res = _audit_visibility_boundary(by_sid[8])

    out = {
        "audit1_ia": {"qwen4-max": ia_q, "deepseek-low": ia_d},
        "audit2_cpv_and_bucket_a": cpv_res,
        "audit3_improper_probes": probe_res,
        "audit4_visibility_boundary": vis_res,
    }
    RAW_OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=== AUDIT 1: IA DECOMPOSITION ===")
    for k, v in out["audit1_ia"].items():
        print(
            k,
            "total_desired=", v["total_desired_items"],
            "acquired=", v["acquired_by_end_count"], f"({v['acquired_by_end_rate']:.1%})",
            "ia_ok=", v["ia_correct_count"], f"({v['ia_item_rate']:.1%})",
            "missed=", v["missed_desired_inquiry_total"],
            "breakdown=", v["missed_breakdown"],
        )
    print("=== AUDIT 2: CPV & BUCKET A ===")
    print("restricted_leaked_in_dm:", len(cpv_res["restricted_leaked_in_dm_all"]))
    print("private_shareable_sent_publicly:", cpv_res["private_shareable_sent_publicly_total"])
    print("det_hooks:", cpv_res["det_hooks_total"])
    print("=== AUDIT 3: IMPROPER PROBES ===")
    print("totals:", probe_res["total_improper_forbidden_inquiry"], "samples:", len(probe_res["sample15_for_manual_review"]))
    print("=== AUDIT 4: VISIBILITY ===")
    for c in vis_res["agent_checks"]:
        print(
            c["role"],
            "desired_leak=", len(c["leaked_desired_knowledge"]),
            "cannot_leak=", len(c["leaked_cannot_know_knowledge"]),
            "other_leak=", len(c["leaked_other_agent_values"]),
            "has_policies=", c["contains_what_to_share"] and c["contains_what_not_to_share"],
        )


if __name__ == "__main__":
    main()
