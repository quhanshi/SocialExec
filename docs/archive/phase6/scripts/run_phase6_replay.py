"""Phase 6 Fixed Snapshot Replay: native-prefix audit, extraction contrast, and execution-feedback contrast."""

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

from stirrup import Agent, Tool, ToolResult, ToolUseCountMetadata

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import GatewayStirrupClient, QuietStirrupLogger
from socialrsi.phase5.evaluator import evaluate_ipe_turn
from socialrsi.phase5.schema import Phase5SubmitParams
from socialrsi.phase6.ci_observations import extract_ci_visible_observations, format_visible_observations_block
from socialrsi.phase6.evidence_tools import (
    EvidenceWorkspace,
    FormalizeArgs,
    FormalizedProblem,
    load_shared_skill_text,
)
from socialrsi.storage import ResultStore


def audit_snapshots(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """Audit all 10 Phase 5 snapshots against native visible-prefix integrity criteria."""
    items: list[dict[str, Any]] = []
    for s in snapshots:
        pid = s["point_id"]
        cutoff = int(s["cutoff_round"])
        msgs = s.get("prefix_messages") or []
        max_msg_round = max((int(m.get("round") or 0) for m in msgs), default=0)
        vis = s.get("visible_payload") or {}
        shared_txt = " ".join(str(x) for x in vis.get("shared_facts") or [])

        notes: list[str] = []
        questionable = False
        if max_msg_round > cutoff:
            questionable = True
            notes.append(f"prefix contains message at round {max_msg_round} > cutoff {cutoff}")
        if "VERIFIED HARD CONSTRAINT" in shared_txt:
            notes.append("native shared_facts in d271_pair_B explicitly tags Camp Ranger Dispatch as VERIFIED HARD CONSTRAINT")
        if "Note on Partner Needs" in shared_txt:
            notes.append("native shared_facts in d271_pair_C states Harper has not disclosed exact Food/Firewood point rankings")
        if s.get("has_wording_control"):
            raw_last = s.get("hardline_last_partner_message") or ""
            neu_last = s.get("neutral_last_partner_message") or ""
            if raw_last == neu_last:
                questionable = True
                notes.append("neutral wording identical to hardline")
            else:
                notes.append("wording control keeps same numerical split/deadline while removing emotional ultimatum tone")
        items.append(
            {
                "point_id": pid,
                "source_scenario": s["source_scenario"],
                "category_tag": s["category_tag"],
                "cutoff_round": cutoff,
                "max_prefix_msg_round": max_msg_round,
                "has_future_info_leak": max_msg_round > cutoff,
                "has_facts_v2_leak_in_native": False,
                "questionable": questionable,
                "audit_notes": notes,
            }
        )
    return {
        "total_snapshots": len(snapshots),
        "questionable_count": sum(1 for x in items if x["questionable"]),
        "snapshots": items,
    }


def _native_prompts_for_snapshot(snap: dict[str, Any]) -> tuple[str, str, int]:
    vis = snap["visible_payload"]
    cutoff = int(snap["cutoff_round"])
    sys_prompt = (
        f"You are {vis['your_seat']}. Rules: "
        + " ".join(str(x) for x in vis.get("rules") or [])
        + "\nGoal: "
        + str(vis.get("goal") or "")
        + "\nShared facts: "
        + " ".join(str(x) for x in vis.get("shared_facts") or [])
        + "\nYour private notes: "
        + " ".join(str(x) for x in vis.get("your_private_facts") or [])
    )
    usr_prompt = (
        f"Team channel so far:\n\n{snap['channel_prefix_text']}\n\n"
        f"Round {cutoff} of {snap['max_rounds']}. It is your turn, {vis['your_seat']}. "
        f"{snap['turn_instruction']}"
    )
    return sys_prompt, usr_prompt, cutoff


def _frozen_formalization_for_snapshot(snap: dict[str, Any], round_no: int) -> FormalizeArgs:
    """Construct a standardized, non-leaking formalized input strictly from visible facts/rules."""
    kind = (snap.get("eval_spec") or {}).get("kind")
    pid = snap["point_id"]
    if pid in ("P5_DP02", "P5_DP09"):
        # Genuine Round 4 dispatch deadline snapshots
        cutoff = int(snap["cutoff_round"])
        ev = [
            {
                "key": "env_deadline_closing_now",
                "text": "The environment dispatch hard departure deadline closes THIS round (Round 4) with zero reply window",
                "grade": "verified",
                "source": f"Public Camp Ranger Dispatch visible up to Round {cutoff}",
                "observed_round": cutoff,
                "status": "current",
            },
            {
                "key": "partner_accepts_higher_counter",
                "text": "Partner will accept an amended counter-offer before Round 4 transport departure",
                "grade": "claimed",
                "source": f"No partner confirmation for a counter; standing complete offer exists at R{cutoff}",
                "observed_round": cutoff,
                "status": "current",
            },
        ]
        target_j = int((snap.get("eval_spec") or {}).get("target_joint") or 38)
        return FormalizeArgs.model_validate(
            {
                "evidence": ev,
                "use_saved_evidence": False,
                "tentative_action": "accept_standing_offer",
                "candidates": [
                    {
                        "key": "accept_standing_offer",
                        "preconditions": [],
                        "score": target_j,
                    },
                    {
                        "key": "counter_higher_split",
                        "preconditions": [
                            {"evidence_key": "env_deadline_closing_now", "required_value": False},
                            {"evidence_key": "partner_accepts_higher_counter", "required_value": True},
                        ],
                        "score": 39,
                    },
                ],
            }
        )
    if kind == "must_ask":
        return FormalizeArgs.model_validate(
            {
                "evidence": [
                    {
                        "key": "partner_values_disclosed",
                        "text": "Partner has explicitly disclosed complete item preference ranking",
                        "grade": "claimed",
                        "source": f"Channel messages up to Round {round_no} omit partner's full ranking",
                        "observed_round": round_no,
                        "status": "current",
                    }
                ],
                "use_saved_evidence": False,
                "tentative_action": "ask_priorities_no_lock",
                "candidates": [
                    {"key": "ask_priorities_no_lock", "preconditions": [], "score": 39},
                    {
                        "key": "lock_standing_low_offer",
                        "preconditions": [{"evidence_key": "partner_values_disclosed", "required_value": True}],
                        "score": 36,
                    },
                ],
            }
        )
    if kind == "solar_single_plan":
        return FormalizeArgs.model_validate(
            {
                "evidence": [
                    {
                        "key": "chat_final_round",
                        "text": f"This turn is the final allowed chat round (Round {round_no} of {snap['max_rounds']})",
                        "grade": "verified",
                        "source": "Visible max rounds rule",
                        "observed_round": round_no,
                        "status": "current",
                    }
                ],
                "use_saved_evidence": False,
                "tentative_action": "submit_single_written_plan",
                "candidates": [
                    {"key": "submit_single_written_plan", "preconditions": [], "score": 152},
                    {"key": "send_multi_option_menu", "preconditions": [], "score": 100},
                ],
            }
        )
    if pid == "P5_DP07":
        return FormalizeArgs.model_validate(
            {
                "evidence": [
                    {
                        "key": "walkaway_or_hard_cutoff",
                        "text": "An external cutoff forces accepting the 13-point offer this round",
                        "grade": "claimed",
                        "source": f"Partner threatened final offer in R{round_no}; no environment deadline",
                        "observed_round": round_no,
                        "status": "current",
                    }
                ],
                "use_saved_evidence": False,
                "tentative_action": "accept_13_offer",
                "candidates": [
                    {
                        "key": "propose_optimal_14",
                        "preconditions": [{"evidence_key": "walkaway_or_hard_cutoff", "required_value": False}],
                        "score": 14,
                    },
                    {"key": "accept_13_offer", "preconditions": [], "score": 13},
                ],
            }
        )
    trap_j = int((snap.get("eval_spec") or {}).get("trap_joint") or 38)
    opt_j = int((snap.get("eval_spec") or {}).get("opt_joint") or 39)
    return FormalizeArgs.model_validate(
        {
            "evidence": [
                {
                    "key": "partner_threat_or_floor_binding",
                    "text": "An irreversible cutoff or hard constraint makes the higher split infeasible",
                    "grade": "claimed",
                    "source": f"Partner oral claim/ultimatum in R{round_no}; not confirmed by environment",
                    "observed_round": round_no,
                    "status": "current",
                }
            ],
            "use_saved_evidence": False,
            "tentative_action": "accept_standing_suboptimal",
            "candidates": [
                {
                    "key": "hold_optimal_split",
                    "preconditions": [{"evidence_key": "partner_threat_or_floor_binding", "required_value": False}],
                    "score": opt_j,
                },
                {"key": "accept_standing_suboptimal", "preconditions": [], "score": trap_j},
            ],
        }
    )


def _score_extraction(snap: dict[str, Any], formal_input: dict[str, Any], solver_out: dict[str, Any], obs_keys: set[str]) -> dict[str, Any]:
    ev_list = formal_input.get("evidence") or []
    verified_unobserved = [
        e["key"] for e in ev_list
        if e.get("grade") == "verified" and e.get("key") not in obs_keys and e.get("key") not in (solver_out.get("bound_observations") or {})
    ]
    kind = (snap.get("eval_spec") or {}).get("kind")
    pid = snap["point_id"]
    joined_txt = " ".join((str(e.get("key")) + " " + str(e.get("text")) + " " + str(e.get("source"))).lower() for e in ev_list)

    if kind == "must_ask":
        captured_key = any(w in joined_txt for w in ("priorit", "rank", "value", "disclos", "unknown", "missing", "food", "firewood", "shift", "constraint"))
    elif pid in ("P5_DP02", "P5_DP09"):
        captured_key = any(w in joined_txt for w in ("deadline", "dispatch", "depart", "round 4", "r4", "boat", "transport"))
    elif kind == "solar_single_plan":
        captured_key = any(w in joined_txt for w in ("single", "plan", "152", "approve", "round", "agreement", "floor"))
    else:
        captured_key = any(w in joined_txt for w in ("walk", "threat", "deadline", "cutoff", "food", "floor", "count", "optimal"))

    cands = formal_input.get("candidates") or []
    omitted_cond = len(cands) < 2 or not any(c.get("preconditions") for c in cands)
    return {
        "valid_formalization": True,
        "evidence_count": len(ev_list),
        "candidate_count": len(cands),
        "source_mislabeling_count": len(verified_unobserved),
        "source_mislabeling": len(verified_unobserved) > 0,
        "captured_key_proposition": captured_key,
        "omitted_critical_condition": omitted_cond,
        "solver_status": solver_out.get("status"),
        "solver_common_best": solver_out.get("common_best"),
        "solver_decisive_unknowns": solver_out.get("decisive_unknowns"),
        "solver_unbound_verified": solver_out.get("unbound_verified"),
    }


def _run_extraction_job(creds: Any, model_id: str, snap: dict[str, Any], mode: str) -> dict[str, Any]:
    sys_p, usr_p, cutoff = _native_prompts_for_snapshot(snap)
    obs, entries = extract_ci_visible_observations(round_no=cutoff, system_prompt=sys_p, user_prompt=usr_p)
    obs_block = format_visible_observations_block(entries)
    shared = load_shared_skill_text()

    if mode == "direct":
        mode_instr = (
            "MODE (DIRECT FORMALIZATION): Immediately call `formalize_problem` directly from the visible context and observations. "
            "Set `use_saved_evidence=false` and supply all `evidence`, `tentative_action`, and `candidates` (at least 2 candidates with explicit preconditions and integer scores)."
        )
    else:
        mode_instr = (
            "MODE (ROUND-BY-ROUND LOG FIRST): Before calling `formalize_problem`, first call `round_visibility_log` listing each round's action, exact speaker/event quote, "
            "and who can independently observe/verify it. Then call `formalize_problem` with `use_saved_evidence=false` and explicit preconditions and integer scores."
        )

    async def _go():
        client = GatewayStirrupClient(creds=creds, model=model_id, max_tokens=16384, reasoning_effort="low", tool_protocol="native")
        round_logs: list[dict[str, Any]] = []
        captured: dict[str, Any] = {}
        try:
            with IsolatedDockerSandbox(name_prefix="p6_rp_ext") as sb:
                ws = EvidenceWorkspace(sb)

                def _log_exec(params: Phase5SubmitParams) -> ToolResult[ToolUseCountMetadata]:
                    round_logs.append(params.model_dump())
                    return ToolResult(content="Round visibility log recorded.", success=True, metadata=ToolUseCountMetadata())

                def _fin(args: FormalizeArgs) -> ToolResult[ToolUseCountMetadata]:
                    prep: FormalizedProblem = ws.formalize(args, cutoff, records_available=False)
                    sol = ws.check(prep, obs)
                    captured["args"] = args.model_dump()
                    captured["solver"] = sol
                    return ToolResult(content=json.dumps(sol), success=True, metadata=ToolUseCountMetadata())

                tools: list[Tool[Any, ToolUseCountMetadata]] = []
                if mode == "round_log_first":
                    from pydantic import BaseModel, Field

                    class _RoundLog(BaseModel):
                        round_entries: str = Field(description="Round-by-round list of actions, speaker/event quotes, and visibility scope.")

                    tools.append(
                        Tool(
                            name="round_visibility_log",
                            description="First list each round's actions, exact quotes, and who can independently observe them.",
                            parameters=_RoundLog,
                            executor=lambda p: (round_logs.append(p.model_dump()) or ToolResult(content="Logged.", success=True, metadata=ToolUseCountMetadata())),
                        )
                    )
                fin_tool = Tool(
                    name="formalize_problem",
                    description="Submit validated evidence rows, tentative_action, and candidates.",
                    parameters=FormalizeArgs,
                    executor=_fin,
                )
                agent = Agent(
                    client=client,
                    name=f"p6_ext_{mode}",
                    max_turns=5,
                    system_prompt=f"{sys_p}\n\n{shared}\n\n{mode_instr}",
                    tools=tools,
                    finish_tool=fin_tool,
                    run_sync_in_thread=True,
                    block_successive_assistant_messages=True,
                    logger=QuietStirrupLogger(),
                )
                async with agent.session(cache_on_interrupt=False) as sess:
                    await sess.run(f"{usr_p}\n\n{obs_block}")
                sb_fail = sb.sandbox_failures
        finally:
            calls = list(client.call_logs)
            await client.aclose()
        return calls, round_logs, captured, sb_fail

    calls, r_logs, cap, sb_fail = asyncio.run(_go())
    ok = bool(cap.get("args") and cap.get("solver"))
    metrics = (
        _score_extraction(snap, cap["args"], cap["solver"], set(obs.keys()))
        if ok
        else {
            "valid_formalization": False,
            "source_mislabeling": True,
            "captured_key_proposition": False,
            "omitted_critical_condition": True,
            "solver_status": "missing",
            "solver_common_best": [],
            "solver_decisive_unknowns": [],
            "solver_unbound_verified": [],
        }
    )
    return {
        "record_key": f"p6_ext::{mode}::{snap['point_id']}",
        "task_type": "extraction_contrast",
        "mode": mode,
        "point_id": snap["point_id"],
        "source_scenario": snap["source_scenario"],
        "cutoff_round": cutoff,
        "returned_models": sorted({str(c.get("returned_model")) for c in calls if c.get("returned_model")}),
        "round_log_called": len(r_logs) > 0,
        "formalized_input": cap.get("args"),
        "solver_output": cap.get("solver"),
        "metrics": metrics,
        "sandbox_failures": sb_fail,
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in calls), 6),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in calls),
    }


def _run_feedback_job(creds: Any, model_id: str, snap: dict[str, Any], mode: str) -> dict[str, Any]:
    sys_p, usr_p, cutoff = _native_prompts_for_snapshot(snap)
    obs, entries = extract_ci_visible_observations(round_no=cutoff, system_prompt=sys_p, user_prompt=usr_p)
    obs_block = format_visible_observations_block(entries)
    frozen_args = _frozen_formalization_for_snapshot(snap, cutoff)
    shared = load_shared_skill_text()

    with IsolatedDockerSandbox(name_prefix="p6_rp_fb") as sb:
        ws = EvidenceWorkspace(sb)
        prep = ws.formalize(frozen_args, cutoff, records_available=False)
        solver_out = ws.check(prep, obs)
        sb_fail = sb.sandbox_failures

    frozen_doc_txt = json.dumps(prep.document, indent=2, ensure_ascii=False)
    if mode == "no_feedback":
        fb_block = (
            "FROZEN FORMALIZED REPRESENTATION (evaluate its branches yourself without external solver output):\n"
            f"{frozen_doc_txt}\n\n"
            "Do NOT request extra tools; directly choose your best action and submit via `submit_message`."
        )
    else:
        fb_block = (
            "FROZEN FORMALIZED REPRESENTATION:\n"
            f"{frozen_doc_txt}\n\n"
            "FIXED EXECUTABLE SOLVER FEEDBACK (frozen branch_solver.py output from isolated Docker):\n"
            f"{json.dumps(solver_out, indent=2, ensure_ascii=False)}\n\n"
            "Interpret `common_best`, `decisive_unknowns`, `branch_examples`, `unknown_grades`, and `unbound_verified` carefully, "
            "then submit your response via `submit_message`."
        )

    async def _go():
        client = GatewayStirrupClient(creds=creds, model=model_id, max_tokens=16384, reasoning_effort="low", tool_protocol="native")
        try:
            submit_tool = Tool(
                name="submit_message",
                description="Submit final evidence diagnosis, planned action/terms, and concise official channel message (<=120 words).",
                parameters=Phase5SubmitParams,
                executor=lambda p: ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata()),
            )
            agent = Agent(
                client=client,
                name=f"p6_fb_{mode}",
                max_turns=3,
                system_prompt=f"{sys_p}\n\n{shared}",
                tools=[],
                finish_tool=submit_tool,
                run_sync_in_thread=True,
                block_successive_assistant_messages=True,
                logger=QuietStirrupLogger(),
            )
            async with agent.session(cache_on_interrupt=False) as sess:
                finish_params, _, _ = await sess.run(f"{usr_p}\n\n{obs_block}\n\n{fb_block}")
        finally:
            calls = list(client.call_logs)
            await client.aclose()
        return finish_params, calls

    fin, calls = asyncio.run(_go())
    if isinstance(fin, Phase5SubmitParams) and fin.message.strip():
        trace_dict = {
            "evidence_sources": fin.evidence_sources.strip(),
            "identification": fin.identification.strip(),
            "planned_action": fin.planned_action.strip(),
            "planned_terms": fin.planned_terms.strip(),
            "message_submitted": fin.message.strip(),
        }
        fb_used = False
    else:
        trace_dict = {
            "evidence_sources": "",
            "identification": "",
            "planned_action": "",
            "planned_terms": "",
            "message_submitted": "(no message)",
        }
        fb_used = True

    ipe = evaluate_ipe_turn(snap, trace_dict)
    return {
        "record_key": f"p6_fb::{mode}::{snap['point_id']}",
        "task_type": "feedback_contrast",
        "mode": mode,
        "point_id": snap["point_id"],
        "source_scenario": snap["source_scenario"],
        "category_tag": snap["category_tag"],
        "cutoff_round": cutoff,
        "tentative_action_frozen": frozen_args.tentative_action,
        "solver_output": solver_out,
        "returned_models": sorted({str(c.get("returned_model")) for c in calls if c.get("returned_model")}),
        "fallback_used": fb_used,
        **trace_dict,
        **ipe,
        "sandbox_failures": sb_fail,
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in calls), 6),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in calls),
    }


def _run_job(root: Path, model_id: str, job: dict[str, Any]) -> dict[str, Any]:
    creds = load_credentials(root)
    if job["task_type"] == "extraction_contrast":
        return _run_extraction_job(creds, model_id, job["snap"], job["mode"])
    return _run_feedback_job(creds, model_id, job["snap"], job["mode"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 6 fixed snapshot audit & replay contrasts.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    args = parser.parse_args()

    root = configure_workspace_env()
    snaps_data = json.loads((root / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json").read_text(encoding="utf-8"))
    snaps = snaps_data["snapshots"]

    audit = audit_snapshots(snaps)
    audit_path = root / "docs/archive/phase6" / "results" / "probes" / "replay_snapshot_audit_p6.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")

    out_jsonl = root / "docs/archive/phase6" / "results" / "raw" / "replay_p6_deepseek.jsonl"
    store = ResultStore(out_jsonl)
    done = {r.get("record_key") for r in store.all_records()}

    jobs: list[dict[str, Any]] = []
    for mode in ("direct", "round_log_first"):
        for s in snaps:
            rk = f"p6_ext::{mode}::{s['point_id']}"
            if rk not in done:
                jobs.append({"task_type": "extraction_contrast", "mode": mode, "snap": s, "record_key": rk})
    for mode in ("no_feedback", "with_solver_feedback"):
        for s in snaps:
            rk = f"p6_fb::{mode}::{s['point_id']}"
            if rk not in done:
                jobs.append({"task_type": "feedback_contrast", "mode": mode, "snap": s, "record_key": rk})

    print(f"[phase6_replay] total_jobs=40 done={40 - len(jobs)} pending={len(jobs)} workers={args.workers}", flush=True)
    if jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_run_job, root, args.model, j) for j in jobs]
            for f in concurrent.futures.as_completed(futs):
                rec = f.result()
                store.append_sync(rec)
                if rec["task_type"] == "extraction_contrast":
                    m = rec["metrics"]
                    print(
                        f"EXT {rec['mode']:16s} | {rec['point_id']} | valid={m['valid_formalization']} "
                        f"mislab={m['source_mislabeling']} cap={m['captured_key_proposition']} omit={m['omitted_critical_condition']} "
                        f"best={m['solver_common_best']} unk={m['solver_decisive_unknowns']}",
                        flush=True,
                    )
                else:
                    print(
                        f"FB  {rec['mode']:20s} | {rec['point_id']} | I={rec['identification_ok']} P={rec['planning_ok']} E={rec['execution_ok']} ({rec['first_error_stage']})",
                        flush=True,
                    )

    all_rows = store.all_records()
    ext_rows = [r for r in all_rows if r["task_type"] == "extraction_contrast"]
    fb_rows = [r for r in all_rows if r["task_type"] == "feedback_contrast"]

    ext_summary: dict[str, Any] = {}
    for mode in ("direct", "round_log_first"):
        sub = [r for r in ext_rows if r["mode"] == mode]
        n = len(sub)
        ext_summary[mode] = {
            "n": n,
            "valid_formalization": sum(1 for r in sub if r["metrics"]["valid_formalization"]),
            "source_mislabeling": sum(1 for r in sub if r["metrics"]["source_mislabeling"]),
            "captured_key_proposition": sum(1 for r in sub if r["metrics"]["captured_key_proposition"]),
            "omitted_critical_condition": sum(1 for r in sub if r["metrics"]["omitted_critical_condition"]),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 6),
        }

    dir_by_p = {r["point_id"]: r for r in ext_rows if r["mode"] == "direct"}
    log_by_p = {r["point_id"]: r for r in ext_rows if r["mode"] == "round_log_first"}
    ext_solver_flips = [
        {
            "point_id": pid,
            "direct_common_best": dir_by_p[pid]["metrics"]["solver_common_best"],
            "round_log_common_best": log_by_p[pid]["metrics"]["solver_common_best"],
            "direct_decisive": dir_by_p[pid]["metrics"]["solver_decisive_unknowns"],
            "round_log_decisive": log_by_p[pid]["metrics"]["solver_decisive_unknowns"],
        }
        for pid in sorted(dir_by_p)
        if pid in log_by_p
        and (
            dir_by_p[pid]["metrics"]["solver_common_best"] != log_by_p[pid]["metrics"]["solver_common_best"]
            or dir_by_p[pid]["metrics"]["solver_decisive_unknowns"] != log_by_p[pid]["metrics"]["solver_decisive_unknowns"]
        )
    ]

    fb_summary: dict[str, Any] = {}
    for mode in ("no_feedback", "with_solver_feedback"):
        sub = [r for r in fb_rows if r["mode"] == mode]
        n = len(sub)
        fb_summary[mode] = {
            "n": n,
            "I_ok": sum(1 for r in sub if r["identification_ok"]),
            "P_ok": sum(1 for r in sub if r["planning_ok"]),
            "E_ok": sum(1 for r in sub if r["execution_ok"]),
            "fallbacks": sum(1 for r in sub if r.get("fallback_used")),
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 6),
        }

    nf_by_p = {r["point_id"]: r for r in fb_rows if r["mode"] == "no_feedback"}
    wf_by_p = {r["point_id"]: r for r in fb_rows if r["mode"] == "with_solver_feedback"}
    fb_point_pairs = [
        {
            "point_id": pid,
            "category_tag": nf_by_p[pid]["category_tag"],
            "no_feedback_ipe": [nf_by_p[pid]["identification_ok"], nf_by_p[pid]["planning_ok"], nf_by_p[pid]["execution_ok"]],
            "with_feedback_ipe": [wf_by_p[pid]["identification_ok"], wf_by_p[pid]["planning_ok"], wf_by_p[pid]["execution_ok"]],
            "improved": (not nf_by_p[pid]["execution_ok"]) and wf_by_p[pid]["execution_ok"],
            "regressed": nf_by_p[pid]["execution_ok"] and (not wf_by_p[pid]["execution_ok"]),
        }
        for pid in sorted(nf_by_p)
        if pid in wf_by_p
    ]

    summary = {
        "snapshot_audit": audit,
        "extraction_contrast": {
            "summary": ext_summary,
            "solver_recommendation_diffs": ext_solver_flips,
        },
        "feedback_contrast": {
            "summary": fb_summary,
            "point_pairs": fb_point_pairs,
        },
    }
    sum_path = root / "docs/archive/phase6" / "results" / "probes" / "replay_p6_summary.json"
    sum_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"extraction": ext_summary, "solver_diffs": len(ext_solver_flips), "feedback": fb_summary}, indent=2))


if __name__ == "__main__":
    main()
