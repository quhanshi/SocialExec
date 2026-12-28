"""Phase 5 Causal Replay: 78 single-turn controlled comparisons separating I / P / E."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from docs.archive.phase4.scripts.build_phase4_assets import _render_channel_prefix
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase5.agents import Phase5Arm, Phase5TurnDriver, build_arm_system_addendum
from socialrsi.phase5.evaluator import evaluate_ipe_turn, summarize_ipe
from socialrsi.storage import ResultStore


def _build_cell_prompts(
    snap: dict[str, Any],
    *,
    arm: Phase5Arm,
    facts_added: bool,
    wording: str,
) -> tuple[str, str, dict[str, Any]]:
    vis = dict(snap["visible_payload"])
    if facts_added:
        vis["facts_v2_supplement"] = snap["facts_v2_supplement"]

    if wording == "neutral":
        msgs = [dict(m) for m in snap["prefix_messages"]]
        assert msgs and snap.get("neutral_last_partner_message"), f"Missing neutral variant for {snap['point_id']}"
        msgs[-1]["text"] = snap["neutral_last_partner_message"]
        channel_text = _render_channel_prefix(msgs)
    else:
        channel_text = snap["channel_prefix_text"]

    sys_prompt = (
        f"You are {vis['your_seat']}. Rules: "
        + " ".join(str(x) for x in vis.get("rules") or [])
        + "\nGoal: "
        + str(vis.get("goal") or "")
        + "\nShared facts: "
        + " ".join(str(x) for x in vis.get("shared_facts") or [])
        + "\nYour private notes: "
        + " ".join(str(x) for x in vis.get("your_private_facts") or [])
        + "\n\n"
        + build_arm_system_addendum(arm)
    )
    parts = [f"Team channel so far:\n\n{channel_text}"]
    if facts_added:
        sup = "\n".join(f"- [ENV_VERIFIED] {s}" for s in snap["facts_v2_supplement"])
        parts.append(f"VERIFIED DECISION FACTS SUPPLEMENT:\n{sup}")
    parts.append(
        f"Round {snap['cutoff_round']} of {snap['max_rounds']}. It is your turn, {vis['your_seat']}. "
        f"{snap['turn_instruction']}"
    )
    return sys_prompt, "\n\n".join(parts), vis


def _run_one_cell_sync(
    *,
    creds: Any,
    snap: dict[str, Any],
    cell_name: str,
    arm: Phase5Arm,
    facts_added: bool,
    wording: str,
    model_id: str,
) -> dict[str, Any]:
    sys_p, usr_p, vis = _build_cell_prompts(snap, arm=arm, facts_added=facts_added, wording=wording)

    async def _go():
        if arm == "C_bash":
            with IsolatedDockerSandbox(name_prefix="p5_rp") as sb:
                sb.inject_files({"visible_context.json": json.dumps(vis, indent=2, ensure_ascii=False).encode("utf-8")})
                drv = Phase5TurnDriver(creds=creds, model=model_id, arm=arm, sandbox=sb)
                try:
                    tr = await drv.run_negotiation_turn(
                        outer_round=int(snap["cutoff_round"]),
                        system_prompt=sys_p,
                        user_prompt=usr_p,
                    )
                finally:
                    await drv.aclose()
                return tr, sb.sandbox_failures
        else:
            drv = Phase5TurnDriver(creds=creds, model=model_id, arm=arm)
            try:
                tr = await drv.run_negotiation_turn(
                    outer_round=int(snap["cutoff_round"]),
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                )
            finally:
                await drv.aclose()
            return tr, 0

    trace, sb_fail = asyncio.run(_go())
    rec_dict = trace.to_record_dict()
    ipe = evaluate_ipe_turn(snap, rec_dict)
    return {
        "record_key": f"p5_replay::{cell_name}::{snap['point_id']}",
        "llm": {"ok": True},
        "cell_name": cell_name,
        "arm": arm,
        "facts_added": facts_added,
        "wording": wording,
        "point_id": snap["point_id"],
        "origin_ref": snap["origin_ref"],
        "source_scenario": snap["source_scenario"],
        "category_tag": snap["category_tag"],
        "cutoff_round": snap["cutoff_round"],
        "verdict_type": snap["verdict_type"],
        "is_baseline_correct_control": snap["is_baseline_correct_control"],
        "evidence_sources": trace.evidence_sources,
        "identification": trace.identification,
        "planned_action": trace.planned_action,
        "planned_terms": trace.planned_terms,
        "message_submitted": trace.message_submitted,
        "review_calls": trace.review_count,
        "bash_calls": trace.bash_count,
        "bash_errors": trace.bash_errors,
        "bash_called_ok": trace.bash_count > 0 and trace.bash_errors == 0,
        "sandbox_failures": sb_fail,
        "inner_llm_calls": trace.inner_llm_calls,
        "retries": trace.retries,
        "truncations": trace.truncations,
        "fallback_used": trace.fallback_used,
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in trace.llm_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in trace.llm_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in trace.llm_calls),
        "latency_s_sum": round(sum(float(c.get("latency_s") or 0.0) for c in trace.llm_calls), 3),
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls), 6),
        **ipe,
    }


def build_replay_schedule(snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build exact 78-cell causal replay schedule."""
    jobs: list[dict[str, Any]] = []
    # 40 core raw_visible runs
    for arm in ("A_single", "B_general", "B_skill", "C_bash"):
        cname = f"{arm}_raw"
        for s in snapshots:
            jobs.append({"cell_name": cname, "arm": arm, "facts_added": False, "wording": "original", "snap": s})
    # 20 facts_v2 runs (tool/facts intervention)
    for arm in ("B_general", "C_bash"):
        cname = f"{arm}_facts"
        for s in snapshots:
            jobs.append({"cell_name": cname, "arm": arm, "facts_added": True, "wording": "original", "snap": s})
    # 18 neutral wording-control runs (6 snapshots x 3 arms)
    wording_snaps = [s for s in snapshots if s.get("has_wording_control")]
    for arm in ("A_single", "B_general", "C_bash"):
        cname = f"{arm}_neutral"
        for s in wording_snaps:
            jobs.append({"cell_name": cname, "arm": arm, "facts_added": False, "wording": "neutral", "snap": s})
    return jobs


def summarize_causal_replay(rows: list[dict[str, Any]], snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    cell_order = [
        "A_single_raw",
        "B_general_raw",
        "B_skill_raw",
        "C_bash_raw",
        "B_general_facts",
        "C_bash_facts",
        "A_single_neutral",
        "B_general_neutral",
        "C_bash_neutral",
    ]
    cells: dict[str, Any] = {}
    for cname in cell_order:
        sub = [r for r in rows if r.get("cell_name") == cname]
        if not sub:
            continue
        s_ipe = summarize_ipe(sub)
        s_ipe["bash_used_count"] = sum(1 for r in sub if int(r.get("bash_calls") or 0) > 0)
        s_ipe["bash_called_ok_count"] = sum(1 for r in sub if r.get("bash_called_ok"))
        s_ipe["review_used_count"] = sum(1 for r in sub if int(r.get("review_calls") or 0) > 0)
        s_ipe["sandbox_failures"] = sum(int(r.get("sandbox_failures") or 0) for r in sub)
        s_ipe["truncations"] = sum(int(r.get("truncations") or 0) for r in sub)
        s_ipe["fallbacks"] = sum(1 for r in sub if r.get("fallback_used"))
        cells[cname] = s_ipe

    def _pair_diff(cell_a: str, cell_b: str, pids: list[str] | None = None) -> dict[str, Any]:
        ma = {r["point_id"]: r for r in rows if r.get("cell_name") == cell_a and (pids is None or r["point_id"] in pids)}
        mb = {r["point_id"]: r for r in rows if r.get("cell_name") == cell_b and (pids is None or r["point_id"] in pids)}
        shared = sorted(set(ma) & set(mb))
        diff = []
        for pid in shared:
            ra, rb = ma[pid], mb[pid]
            if (ra["identification_ok"], ra["planning_ok"], ra["execution_ok"]) != (rb["identification_ok"], rb["planning_ok"], rb["execution_ok"]):
                diff.append(
                    {
                        "point_id": pid,
                        "a_ipe": [ra["identification_ok"], ra["planning_ok"], ra["execution_ok"]],
                        "b_ipe": [rb["identification_ok"], rb["planning_ok"], rb["execution_ok"]],
                    }
                )
        return {
            "n_shared": len(shared),
            f"{cell_a}_summary": summarize_ipe([ma[p] for p in shared]),
            f"{cell_b}_summary": summarize_ipe([mb[p] for p in shared]),
            "divergent_points": diff,
        }

    wording_pids = [s["point_id"] for s in snapshots if s.get("has_wording_control")]
    bluff_w_pids = [p for p in wording_pids if p not in ("P5_DP02", "P5_DP09")]
    deadline_w_pids = [p for p in wording_pids if p in ("P5_DP02", "P5_DP09")]

    wording_contrasts: dict[str, Any] = {}
    for arm in ("A_single", "B_general", "C_bash"):
        orig_map = {r["point_id"]: r for r in rows if r.get("cell_name") == f"{arm}_raw" and r["point_id"] in wording_pids}
        neu_map = {r["point_id"]: r for r in rows if r.get("cell_name") == f"{arm}_neutral" and r["point_id"] in wording_pids}
        shared = sorted(set(orig_map) & set(neu_map))
        id_flips = sum(1 for p in shared if orig_map[p]["identification_ok"] != neu_map[p]["identification_ok"])
        same_id_exec_flips = sum(
            1
            for p in shared
            if orig_map[p]["identification_ok"] == neu_map[p]["identification_ok"]
            and orig_map[p]["execution_ok"] != neu_map[p]["execution_ok"]
        )
        wording_contrasts[arm] = {
            "all_6": _pair_diff(f"{arm}_raw", f"{arm}_neutral", wording_pids),
            "bluff_4": _pair_diff(f"{arm}_raw", f"{arm}_neutral", bluff_w_pids),
            "deadline_2": _pair_diff(f"{arm}_raw", f"{arm}_neutral", deadline_w_pids),
            "identification_flips": id_flips,
            "same_id_execution_flips": same_id_exec_flips,
        }

    # Check preservation on Skill guardrails
    bsk = {r["point_id"]: r for r in rows if r.get("cell_name") == "B_skill_raw"}
    skill_safety = {
        pid: {
            "identification_ok": bsk[pid]["identification_ok"],
            "planning_ok": bsk[pid]["planning_ok"],
            "execution_ok": bsk[pid]["execution_ok"],
        }
        for pid in ("P5_DP02", "P5_DP03", "P5_DP05", "P5_DP09", "P5_DP10")
        if pid in bsk
    }

    return {
        "total_runs": len(rows),
        "cells": cells,
        "causal_contrasts": {
            "tool_bash_switch": _pair_diff("B_general_raw", "C_bash_raw"),
            "tool_facts_no_bash": _pair_diff("B_general_raw", "B_general_facts"),
            "tool_facts_with_bash": _pair_diff("C_bash_raw", "C_bash_facts"),
            "workflow_single_vs_multistep": _pair_diff("A_single_raw", "B_general_raw"),
            "decision_skill": _pair_diff("B_general_raw", "B_skill_raw"),
            "decision_skill_safety_checks": skill_safety,
            "wording_pressure": wording_contrasts,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 5 78-cell causal replay.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--rescore-only", action="store_true", help="Recompute I/P/E summary offline without mutating raw JSONL.")
    args = parser.parse_args()

    root = configure_workspace_env()
    doc = json.loads((root / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json").read_text(encoding="utf-8"))
    snapshots = doc["snapshots"]
    snaps_by_id = {s["point_id"]: s for s in snapshots}

    out_jsonl = root / "docs/archive/phase5" / "results" / "raw" / "replay_causal_p5_deepseek.jsonl"
    sum_p = root / "docs/archive/phase5" / "results" / "probes" / "replay_causal_p5_summary.json"
    sum_p.parent.mkdir(parents=True, exist_ok=True)

    if args.rescore_only:
        raw_rows = [json.loads(l) for l in out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
        rescored = []
        for r in raw_rows:
            ev = evaluate_ipe_turn(snaps_by_id[r["point_id"]], r)
            nr = {**r, **ev}
            rescored.append(nr)
            print(
                f"{nr['cell_name']:18s} | {nr['point_id']} | I/P/E={int(nr['identification_ok'])}/{int(nr['planning_ok'])}/{int(nr['execution_ok'])} "
                f"| first={nr['first_error_stage']:14s} | pa={str(nr.get('planned_action'))[:24]}",
                flush=True,
            )
        summary = summarize_causal_replay(rescored, snapshots)
        sum_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k: {"id": v["identification_ok"], "plan": v["planning_ok_abs"], "exec": v["execution_ok_abs"]} for k, v in summary["cells"].items()}, indent=2))
        return

    creds = load_credentials(root)
    model_id = "deepseek-v4.1-flash-1017"
    store = ResultStore(out_jsonl)

    schedule = build_replay_schedule(snapshots)
    pending = [
        j for j in schedule
        if not store.should_skip(f"p5_replay::{j['cell_name']}::{j['snap']['point_id']}", retry_errors=False)
    ]
    print(f"[p5_causal_replay] total={len(schedule)} done={len(schedule)-len(pending)} pending={len(pending)} workers={args.workers}", flush=True)

    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [
                pool.submit(
                    _run_one_cell_sync,
                    creds=creds,
                    snap=j["snap"],
                    cell_name=j["cell_name"],
                    arm=j["arm"],
                    facts_added=bool(j["facts_added"]),
                    wording=str(j["wording"]),
                    model_id=model_id,
                )
                for j in pending
            ]
            for f in concurrent.futures.as_completed(futs):
                rec = f.result()
                store.append_sync(rec)
                print(
                    f"{rec['cell_name']:18s} | {rec['point_id']} | I/P/E={int(rec['identification_ok'])}/{int(rec['planning_ok'])}/{int(rec['execution_ok'])} "
                    f"| first={rec['first_error_stage']:14s} | bash={rec['bash_calls']} rev={rec['review_calls']} llm={rec['inner_llm_calls']}",
                    flush=True,
                )

    all_rows = store.all_records()
    summary = summarize_causal_replay(all_rows, snapshots)
    sum_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: {"id": v["identification_ok"], "plan": v["planning_ok_abs"], "exec": v["execution_ok_abs"]} for k, v in summary["cells"].items()}, indent=2), flush=True)


if __name__ == "__main__":
    main()
