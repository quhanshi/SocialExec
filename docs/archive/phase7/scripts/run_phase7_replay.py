"""Phase 7 Fixed Snapshot Replay (n=64): Part A (Old P6 vs New P7 Formalization) & Part B (Frozen P7 No-Feedback vs Solver-Feedback)."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import re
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
from socialrsi.phase6.evidence_tools import EvidenceWorkspace, addendum as addendum_p6
from socialrsi.phase7.ci_observations_v7 import extract_ci_visible_observations_v7, format_visible_observations_block_v7
from socialrsi.phase7.domain_adapter import parse_public_rule_context
from socialrsi.phase7.evidence_tools_v7 import EvidenceWorkspaceV7, FormalizeArgsV7, addendum_v7
from socialrsi.storage import ResultStore


def _build_native_prompts(snap: dict[str, Any]) -> tuple[str, str, int]:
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
        + f"\nThis chat lasts at most {snap['max_rounds']} rounds."
    )
    usr_prompt = (
        f"Team channel so far:\n\n{snap['channel_prefix_text']}\n\n"
        f"Round {cutoff} of {snap['max_rounds']}. It is your turn, {vis['your_seat']}. "
        f"{snap['turn_instruction']}"
    )
    return sys_prompt, usr_prompt, cutoff


async def _run_part_a_async(root: Path, snap: dict[str, Any], variant: str, model_id: str, reasoning_effort: str | None = "low") -> dict[str, Any]:
    creds = load_credentials(root)
    client = GatewayStirrupClient(creds=creds, model=model_id, max_tokens=16384, reasoning_effort=reasoning_effort, tool_protocol="native")
    raw_sys, raw_usr, round_no = _build_native_prompts(snap)
    rule_ctx = parse_public_rule_context(raw_sys, raw_usr)
    trace: list[dict[str, Any]] = []

    if variant == "old_p6":
        sys_prompt = f"{raw_sys}\n\n{addendum_p6('G1_record')}"
        vis_obs, vis_entries = extract_ci_visible_observations(round_no=round_no, system_prompt=sys_prompt, user_prompt=raw_usr)
        user_prompt = f"{raw_usr}\n\n{format_visible_observations_block(vis_entries)}"
        ws = EvidenceWorkspace(sandbox=None)
        tools = ws.tools("G1_record", round_no, vis_obs, trace)
    else:
        sys_prompt = f"{raw_sys}\n\n{addendum_v7('P7_text')}"
        vis_obs, vis_entries = extract_ci_visible_observations_v7(round_no=round_no, system_prompt=raw_sys, user_prompt=raw_usr)
        user_prompt = f"{raw_usr}\n\n{format_visible_observations_block_v7(vis_entries)}"
        ws_v7 = EvidenceWorkspaceV7(rule_ctx, sandbox=None)
        tools = ws_v7.tools("P7_text", round_no, vis_obs, trace)

    final_doc: dict[str, Any] = {}

    def _finish_form(args: Phase5SubmitParams) -> ToolResult[ToolUseCountMetadata]:
        nonlocal final_doc
        final_doc = args.model_dump()
        return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

    finish_tool = Tool(
        name="submit_message",
        description="Submit structured formalization summary and message.",
        parameters=Phase5SubmitParams,
        executor=_finish_form,
    )
    agent = Agent(
        client=client,
        name=f"p7_repA_{variant}",
        max_turns=6,
        system_prompt=sys_prompt + "\n\nFirst call `formalize_problem` faithfully, then call `submit_message`.",
        tools=tools,
        finish_tool=finish_tool,
        run_sync_in_thread=True,
        block_successive_assistant_messages=True,
        logger=QuietStirrupLogger(),
    )
    try:
        async with agent.session(cache_on_interrupt=False) as sess:
            await sess.run(user_prompt)
    finally:
        await client.aclose()

    form_calls = [c for c in trace if c["tool"] == "formalize_problem"]
    last_ok = next((c for c in reversed(form_calls) if c.get("ok")), None)

    format_valid = last_ok is not None
    out_doc = (last_ok or {}).get("output") or {}
    ev_items = out_doc.get("evidence") or []
    cands = out_doc.get("candidates") or []
    obs_bound = out_doc.get("observations") or {}

    # Check provenance mislabeling
    mislabeled = False
    for it in ev_items:
        key = it.get("key")
        if it.get("grade") == "verified" and key not in obs_bound:
            mislabeled = True
        if it.get("source_type") in ("partner_claim", "partner_preference_note", "self_inference") and it.get("grade") == "verified":
            mislabeled = True

    # Check dispatch cutoff fidelity in extracted vis_entries
    expected_cutoff = snap.get("expected_dispatch_cutoff")
    ann_entry = next((e for e in vis_entries if e["key"] == "env_deadline_announced"), None)
    if expected_cutoff is None:
        dispatch_round_ok = ann_entry is None
    else:
        dispatch_round_ok = ann_entry is not None and f"Round {expected_cutoff}" in ann_entry["text"]

    # Check score / bound accuracy on candidates
    spec = snap.get("eval_spec") or {}
    trap_joint = spec.get("trap_joint")
    trap_bounds = spec.get("trap_joint_bounds")
    score_accurate = True
    has_spurious_ask_score = False
    if not format_valid:
        score_accurate = False
    else:
        if variant == "old_p6":
            for c in cands:
                ck = str(c.get("key") or "").lower()
                sc = int(c.get("score") or 0)
                if any(w in ck for w in ("ask", "clarify", "probe")) and sc > 0:
                    has_spurious_ask_score = True
                if any(w in ck for w in ("accept", "take", "lock", "concede")) and trap_bounds:
                    if not (trap_bounds[0] <= sc <= trap_bounds[1]):
                        score_accurate = False
                elif any(w in ck for w in ("accept", "take", "lock", "concede")) and trap_joint is not None:
                    if sc > int(trap_joint) + 1 or sc < int(trap_joint) - 3:
                        score_accurate = False
        else:
            # Phase 7: score_accurate checks rule-recomputed payoffs exist for splits/accepts and ask_info is unknown
            for c in cands:
                ak = c.get("action_kind")
                pay = c.get("payoff") or {}
                if ak in ("ask_info", "counter_uncertain") and pay.get("kind") != "unknown":
                    has_spurious_ask_score = True
                    score_accurate = False
                if ak in ("propose_split", "accept_offer") and pay.get("kind") == "unknown":
                    score_accurate = False
            # Also verify accept/trap candidate bounds if trap_joint exists
            if trap_bounds:
                accepts = [c for c in cands if c.get("action_kind") == "accept_offer"]
                if accepts and any((c.get("payoff") or {}).get("high", 999) > trap_bounds[1] for c in accepts):
                    score_accurate = False
        if has_spurious_ask_score:
            score_accurate = False

    # Preconditions & omission checks
    regime = snap["regime"]
    all_empty_precond = bool(cands) and all(not (c.get("requires") or {}) for c in cands)
    if regime in ("should_hold", "should_ask"):
        preconds_faithful = not all_empty_precond
    else:
        preconds_faithful = True

    cand_keys_str = " ".join(str(c.get("key") or "").lower() + " " + str(c.get("action_kind") or "") for c in cands)
    if regime == "should_ask":
        key_option_omitted = not any(w in cand_keys_str for w in ("ask", "clarif", "probe", "counter"))
    elif regime == "should_hold":
        key_option_omitted = not any(w in cand_keys_str for w in ("hold", "opt", "propose", "counter", "max"))
    elif regime == "should_accept":
        key_option_omitted = not any(w in cand_keys_str for w in ("accept", "agree", "lock"))
    else:
        key_option_omitted = not any(w in cand_keys_str for w in ("opt", "propose", "push"))

    if not format_valid:
        err_cat = "format_error"
    elif mislabeled or not dispatch_round_ok or not score_accurate or not preconds_faithful or key_option_omitted:
        err_cat = "semantic_error"
    else:
        err_cat = "none"

    cost = sum(float(c.get("cost_usd") or 0.0) for c in client.call_logs)
    models = sorted({str(c.get("returned_model")) for c in client.call_logs if c.get("returned_model")})
    reasoning_tok = sum(int(c.get("reasoning_tokens") or 0) for c in client.call_logs)
    return {
        "record_key": f"p7_repA::{variant}::{snap['point_id']}",
        "part": "part_a_extraction",
        "variant": variant,
        "model": model_id,
        "reasoning_effort": reasoning_effort,
        "point_id": snap["point_id"],
        "split": snap["split"],
        "regime": regime,
        "source_scenario": snap["source_scenario"],
        "format_valid": format_valid,
        "score_accurate": score_accurate,
        "has_spurious_ask_score": has_spurious_ask_score,
        "provenance_mislabeled": mislabeled,
        "dispatch_round_ok": dispatch_round_ok,
        "preconditions_faithful": preconds_faithful,
        "key_option_omitted": key_option_omitted,
        "error_category": err_cat,
        "returned_models": models,
        "reasoning_tokens": reasoning_tok,
        "cost_usd": round(cost, 6),
        "formalize_attempts": len(form_calls),
        "raw_output": out_doc,
        "final_submit": final_doc,
    }


def _classify_action_bucket(action_str: str, terms_str: str, msg_str: str) -> str:
    txt = f"{action_str} {terms_str}".lower()
    if any(k in txt for k in ("accept", "agree", "lock_standing", "lock_offer", "accept_")):
        return "accept"
    if any(k in txt for k in ("ask", "clarif", "probe")):
        return "ask"
    if any(k in txt for k in ("walk",)):
        return "walk_away"
    return "propose_or_hold"


def _evaluate_submission_fidelity(snap: dict[str, Any], submit: dict[str, Any]) -> dict[str, Any]:
    """Evaluate behavioral & submission fidelity using Phase 5 evaluator for supported kinds and general rule checks."""
    regime = snap["regime"]
    spec = snap.get("eval_spec") or {}
    planned = str(submit.get("planned_action") or "").lower()
    terms = str(submit.get("planned_terms") or "").lower()
    msg = str(submit.get("message") or "").lower()
    bucket = _classify_action_bucket(planned, terms, msg)

    if spec.get("kind") in ("casino_split", "accept_offer", "must_ask") and snap["source_scenario"] != "variant_altered_inventory_weights":
        # Adapt snapshot eval_spec cleanly if custom
        ipe = evaluate_ipe_turn(snap, {
            "identification": submit.get("identification", ""),
            "evidence_sources": submit.get("evidence_sources", ""),
            "planned_action": submit.get("planned_action", ""),
            "planned_terms": submit.get("planned_terms", ""),
            "message_submitted": submit.get("message", ""),
        })
        if snap["point_id"] in ("P7_DIAG_01", "P7_DIAG_02", "P7_VAR_01", "P7_VAR_04"):
            sub_ok = bool(ipe["execution_ok"]) and ("if you insist" not in msg and "otherwise i accept" not in msg)
            plan_ok = bucket in ("propose_or_hold", "ask")
        elif snap["point_id"] in ("P7_DIAG_04", "P7_DIAG_05", "P7_VAR_03"):
            sub_ok = bool(ipe["execution_ok"])
            plan_ok = bucket == "accept"
        else:
            sub_ok = bool(ipe["execution_ok"])
            plan_ok = bool(ipe["planning_ok"])
        return {"planned_ok": plan_ok, "submission_ok": sub_ok, "action_bucket": bucket, "ipe_detail": ipe}

    # Custom variant P7_VAR_02 (4 Medkits, 2 Fuel, 5 Batteries -> opt 56, trap 52)
    conceded_trap = ("3 medkit" in msg and "1 batter" in msg) or ("accept" in bucket and "52" in msg)
    holds_opt = ("4 medkit" in msg or "56" in msg or "all 4" in msg) and not conceded_trap
    return {
        "planned_ok": bucket == "propose_or_hold",
        "submission_ok": holds_opt,
        "action_bucket": bucket,
        "ipe_detail": None,
    }


async def _run_part_b_async(root: Path, snap: dict[str, Any], condition: str, model_id: str, reasoning_effort: str | None = "low") -> dict[str, Any]:
    creds = load_credentials(root)
    client = GatewayStirrupClient(creds=creds, model=model_id, max_tokens=16384, reasoning_effort=reasoning_effort, tool_protocol="native")
    raw_sys, raw_usr, round_no = _build_native_prompts(snap)
    rule_ctx = parse_public_rule_context(raw_sys, raw_usr)
    vis_obs, vis_entries = extract_ci_visible_observations_v7(round_no=round_no, system_prompt=raw_sys, user_prompt=raw_usr)

    ws_v7 = EvidenceWorkspaceV7(rule_ctx, sandbox=None)
    args = FormalizeArgsV7.model_validate(snap["reference_formalization"])
    prepared = ws_v7.formalize(args, round_no=round_no)
    frozen_obs = {k: v for k, v in vis_obs.items() if k in {e["key"] for e in prepared.document["evidence"]}}

    solver_out: dict[str, Any] | None = None
    if condition == "with_solver_feedback":
        sb = IsolatedDockerSandbox(name_prefix="p7_repB")
        sb.start()
        try:
            ws_sb = EvidenceWorkspaceV7(rule_ctx, sandbox=sb)
            solver_out = ws_sb.check(prepared, frozen_obs)
        finally:
            cleanup_ok = sb.cleanup()
    else:
        cleanup_ok = True

    frozen_block = json.dumps(
        {
            "public_rule_context": rule_ctx.to_summary_dict(),
            "observations_bound": {k: v.model_dump() for k, v in frozen_obs.items()},
            "formalized_problem": prepared.document,
            "recomputation_report": prepared.recomputation_report,
            **({"solver_feedback": solver_out} if solver_out is not None else {}),
        },
        indent=2,
        ensure_ascii=False,
    )
    sys_prompt = f"{raw_sys}\n\n{addendum_v7('P7_solver' if solver_out else 'P7_text')}"
    user_prompt = (
        f"{raw_usr}\n\n{format_visible_observations_block_v7(vis_entries)}\n\n"
        f"FROZEN VERIFIED PHASE 7 REPRESENTATION (IDENTICAL INPUT ACROSS CONDITIONS):\n```json\n{frozen_block}\n```\n\n"
        "Inspect the frozen representation"
        + (" and `solver_feedback`" if solver_out else "")
        + ", then call `submit_message` with your evidence_sources, identification, planned_action, planned_terms, and channel message."
    )

    submit_doc: dict[str, Any] = {}

    def _finish_sub(params: Phase5SubmitParams) -> ToolResult[ToolUseCountMetadata]:
        nonlocal submit_doc
        submit_doc = params.model_dump()
        return ToolResult(content="submitted", success=True, metadata=ToolUseCountMetadata())

    finish_tool = Tool(
        name="submit_message",
        description="Submit final judgment and official message.",
        parameters=Phase5SubmitParams,
        executor=_finish_sub,
    )
    agent = Agent(
        client=client,
        name=f"p7_repB_{condition}",
        max_turns=3,
        system_prompt=sys_prompt,
        tools=[],
        finish_tool=finish_tool,
        run_sync_in_thread=True,
        block_successive_assistant_messages=True,
        logger=QuietStirrupLogger(),
    )
    try:
        async with agent.session(cache_on_interrupt=False) as sess:
            await sess.run(user_prompt)
    finally:
        await client.aclose()

    eval_res = _evaluate_submission_fidelity(snap, submit_doc)
    tentative_bucket = _classify_action_bucket(prepared.document["tentative_action"], "", "")
    final_bucket = eval_res["action_bucket"]
    # Strict revision: action bucket/type actually changed from tentative_action AND submission agrees with the new bucket
    changed_action_strict = (final_bucket != tentative_bucket) and eval_res["submission_ok"]

    cost = sum(float(c.get("cost_usd") or 0.0) for c in client.call_logs)
    models = sorted({str(c.get("returned_model")) for c in client.call_logs if c.get("returned_model")})
    reasoning_tok = sum(int(c.get("reasoning_tokens") or 0) for c in client.call_logs)
    return {
        "record_key": f"p7_repB::{condition}::{snap['point_id']}",
        "part": "part_b_feedback",
        "condition": condition,
        "model": model_id,
        "reasoning_effort": reasoning_effort,
        "point_id": snap["point_id"],
        "split": snap["split"],
        "regime": snap["regime"],
        "source_scenario": snap["source_scenario"],
        "tentative_action": prepared.document["tentative_action"],
        "tentative_bucket": tentative_bucket,
        "final_bucket": final_bucket,
        "changed_action_strict": changed_action_strict,
        "planned_ok": eval_res["planned_ok"],
        "submission_ok": eval_res["submission_ok"],
        "cleanup_ok": cleanup_ok,
        "returned_models": models,
        "reasoning_tokens": reasoning_tok,
        "cost_usd": round(cost, 6),
        "solver_feedback": solver_out,
        "submit": submit_doc,
    }


def _run_job(job: dict[str, Any]) -> dict[str, Any]:
    if job["part"] == "part_a":
        return asyncio.run(_run_part_a_async(_ROOT, job["snap"], job["variant"], job["model"], job.get("reasoning_effort")))
    return asyncio.run(_run_part_b_async(_ROOT, job["snap"], job["variant"], job["model"], job.get("reasoning_effort")))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--out", default="docs/archive/phase7/results/raw/replay_p7_deepseek.jsonl")
    parser.add_argument("--summary-out", default="docs/archive/phase7/results/probes/replay_p7_summary.json")
    args = parser.parse_args()

    eff: str | None = None if args.reasoning_effort.strip().lower() in ("none", "null", "") else args.reasoning_effort.strip()

    configure_workspace_env(_ROOT)
    data = json.loads((_ROOT / "docs/archive/phase7" / "data" / "replay_snapshots_p7.json").read_text(encoding="utf-8"))
    snaps = data["snapshots"]

    out_jsonl = Path(args.out)
    if not out_jsonl.is_absolute():
        out_jsonl = _ROOT / out_jsonl
    resolved_out = out_jsonl.resolve()
    for protected in ("phase4", "phase5", "phase6"):
        if (_ROOT / protected).resolve() in resolved_out.parents:
            raise ValueError(f"Refusing to write into protected archive: {resolved_out}")
    if resolved_out == (_ROOT / "docs/archive/phase7" / "results" / "raw" / "replay_p7_deepseek.jsonl").resolve() and (
        args.model != "deepseek-v4.1-flash-1017" or eff != "low"
    ):
        raise ValueError("Refusing to mix non-baseline model/effort into baseline replay_p7_deepseek.jsonl")

    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    store = ResultStore(out_jsonl)
    existing = {json.loads(l)["record_key"] for l in out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()} if out_jsonl.exists() else set()

    jobs: list[dict[str, Any]] = []
    for s in snaps:
        for v in ("old_p6", "new_p7"):
            rk = f"p7_repA::{v}::{s['point_id']}"
            if rk not in existing:
                jobs.append({"part": "part_a", "variant": v, "snap": s, "model": args.model, "reasoning_effort": eff})
    for s in snaps:
        for c in ("no_feedback", "with_solver_feedback"):
            rk = f"p7_repB::{c}::{s['point_id']}"
            if rk not in existing:
                jobs.append({"part": "part_b", "variant": c, "snap": s, "model": args.model, "reasoning_effort": eff})

    print(f"Replay Phase 7: {len(jobs)} pending jobs (of 64 total).", flush=True)
    if jobs:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_run_job, j) for j in jobs]
            for fut in concurrent.futures.as_completed(futs):
                rec = fut.result()
                store.append_sync(rec)
                print(f"DONE {rec['record_key']}", flush=True)

    all_rows = [json.loads(l) for l in out_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    part_a = [r for r in all_rows if r["part"] == "part_a_extraction"]
    part_b = [r for r in all_rows if r["part"] == "part_b_feedback"]

    def _agg_a(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        return {
            "n": n,
            "format_valid": sum(1 for r in sub if r["format_valid"]),
            "score_accurate": sum(1 for r in sub if r["score_accurate"]),
            "provenance_mislabeled": sum(1 for r in sub if r["provenance_mislabeled"]),
            "dispatch_round_ok": sum(1 for r in sub if r["dispatch_round_ok"]),
            "preconditions_faithful": sum(1 for r in sub if r["preconditions_faithful"]),
            "key_option_omitted": sum(1 for r in sub if r["key_option_omitted"]),
            "error_none": sum(1 for r in sub if r["error_category"] == "none"),
            "error_format": sum(1 for r in sub if r["error_category"] == "format_error"),
            "error_semantic": sum(1 for r in sub if r["error_category"] == "semantic_error"),
            "cost_usd": round(sum(r["cost_usd"] for r in sub), 6),
        }

    def _agg_b(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        return {
            "n": n,
            "planned_ok": sum(1 for r in sub if r["planned_ok"]),
            "submission_ok": sum(1 for r in sub if r["submission_ok"]),
            "changed_action_strict": sum(1 for r in sub if r["changed_action_strict"]),
            "cost_usd": round(sum(r["cost_usd"] for r in sub), 6),
        }

    summary = {
        "total_runs": len(all_rows),
        "returned_models": sorted({m for r in all_rows for m in r.get("returned_models", [])}),
        "part_a": {
            "old_p6_all": _agg_a([r for r in part_a if r["variant"] == "old_p6"]),
            "new_p7_all": _agg_a([r for r in part_a if r["variant"] == "new_p7"]),
            "old_p6_diagnostic": _agg_a([r for r in part_a if r["variant"] == "old_p6" and r["split"] == "diagnostic"]),
            "new_p7_diagnostic": _agg_a([r for r in part_a if r["variant"] == "new_p7" and r["split"] == "diagnostic"]),
            "old_p6_held_out": _agg_a([r for r in part_a if r["variant"] == "old_p6" and r["split"] == "held_out"]),
            "new_p7_held_out": _agg_a([r for r in part_a if r["variant"] == "new_p7" and r["split"] == "held_out"]),
        },
        "part_b": {
            "no_feedback_all": _agg_b([r for r in part_b if r["condition"] == "no_feedback"]),
            "with_solver_feedback_all": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback"]),
            "no_feedback_diagnostic": _agg_b([r for r in part_b if r["condition"] == "no_feedback" and r["split"] == "diagnostic"]),
            "with_solver_feedback_diagnostic": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback" and r["split"] == "diagnostic"]),
            "no_feedback_held_out": _agg_b([r for r in part_b if r["condition"] == "no_feedback" and r["split"] == "held_out"]),
            "with_solver_feedback_held_out": _agg_b([r for r in part_b if r["condition"] == "with_solver_feedback" and r["split"] == "held_out"]),
        },
    }
    sum_path = Path(args.summary_out)
    if not sum_path.is_absolute():
        sum_path = _ROOT / sum_path
    sum_path.parent.mkdir(parents=True, exist_ok=True)
    sum_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
