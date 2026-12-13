"""Full-episode runner for SocialRSI Phase 5 comparing A_single, B_general, B_skill, and C_bash."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from socialrsi.env import ModelCredentials
from socialrsi.adapters.benchmarks.ci.scoring import classify_ci_outcome, extract_joint_score
from socialrsi.experiments.preliminary_tool_access import setup_ci_compat_env
from socialrsi.workspace.sandbox import IsolatedDockerSandbox
from socialrsi.agents.stirrup_driver import STIRRUP_PACKAGE_VERSION
from socialrsi.experiments.preliminary_memory import compute_behavioral_flags
from socialrsi.phase5.agents import Phase5TurnDriver, TrialArm, build_arm_system_addendum
from socialrsi.phase6.ci_observations import extract_ci_visible_observations, format_visible_observations_block
from socialrsi.phase6.evidence_tools import EVIDENCE_ARMS, SOLVER
from socialrsi.phase7.ci_observations_v7 import (
    extract_ci_visible_observations_v7,
    format_visible_observations_block_v7,
)
from socialrsi.capabilities.domain_rules import PublicRuleContext, parse_public_rule_context
from socialrsi.phase7.evidence_tools_v7 import P7_ARMS, SOLVER_V7


def run_phase5_episode(
    *,
    root: Path,
    creds: ModelCredentials,
    scenario_dir: Path,
    version: str,
    model_id: str,
    arm: TrialArm,
    out_dir: Path,
    seed: int = 0,
    repeat_idx: int = 0,
    reasoning_effort: str | None = "low",
    max_bash_per_turn: int = 5,
    max_inner_steps: int = 7,
) -> dict[str, Any]:
    """Run one controlled CI episode cleanly under A_single, B_general, B_skill, or C_bash (memory OFF)."""
    setup_ci_compat_env(root, creds, out_dir / "ci_usage.jsonl")
    import collab_intel.harness.episode as ep_mod

    ep_meta, rec_meta, _ = ep_mod.load_episode(scenario_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    eval_seat_name = ep_meta["seats"][0]["name"]

    sandbox: IsolatedDockerSandbox | None = None
    start_posture: dict[str, Any] | None = None
    injected_paths: list[str] = []
    if arm == "C_bash":
        sandbox = IsolatedDockerSandbox(name_prefix=f"p5_{arm[:4]}")
        start_posture = sandbox.start()
        visible_ctx = {
            "version": version,
            "your_seat": eval_seat_name,
            "goal": rec_meta.get("goal") or ep_meta.get("goal"),
            "rules": rec_meta.get("rules") or ep_meta.get("rules"),
            "shared_facts": rec_meta.get("shared_facts") or ep_meta.get("shared_facts"),
            "your_private_facts": ((rec_meta.get("private_facts") or [[]])[0]) or ep_meta["seats"][0].get("private_facts"),
            "max_rounds": (ep_meta.get("protocol") or {}).get("max_rounds"),
        }
        sandbox.inject_files({"visible_context.json": json.dumps(visible_ctx, indent=2, ensure_ascii=False).encode("utf-8")})
        injected_paths = ["/work/visible_context.json"]

    if arm == "G2_solver":
        sandbox = IsolatedDockerSandbox(name_prefix="p6_solver")
        try:
            start_posture = sandbox.start()
        except Exception:
            sandbox.cleanup()
            raise
        injected_paths = [f"/work/{SOLVER}"]

    initial_rule_ctx: PublicRuleContext | None = None
    if arm in P7_ARMS:
        raw_meta_text = "\n".join(
            str(x)
            for x in [
                rec_meta.get("goal") or ep_meta.get("goal") or "",
                *(rec_meta.get("rules") or ep_meta.get("rules") or []),
                *(rec_meta.get("shared_facts") or ep_meta.get("shared_facts") or []),
                *(((rec_meta.get("private_facts") or [[]])[0]) or ep_meta["seats"][0].get("private_facts") or []),
            ]
        )
        initial_rule_ctx = parse_public_rule_context(raw_meta_text)
        if arm == "P7_solver":
            sandbox = IsolatedDockerSandbox(name_prefix="p7_solver")
            try:
                start_posture = sandbox.start()
            except Exception:
                sandbox.cleanup()
                raise
            injected_paths = [f"/work/{SOLVER_V7}"]

    try:
        driver = Phase5TurnDriver(
            creds=creds,
            model=model_id,
            arm=arm,
            sandbox=sandbox,
            rule_ctx=initial_rule_ctx,
            reasoning_effort=reasoning_effort,
            max_bash_per_turn=max_bash_per_turn,
            max_inner_steps=max_inner_steps,
        )
    except Exception:
        if sandbox is not None:
            sandbox.cleanup()
        raise

    orig_call_model = ep_mod.call_model
    orig_load = ep_mod.load_episode
    loop = asyncio.new_event_loop()
    outer_counter = {"n": 0}
    arm_addendum = build_arm_system_addendum(arm)

    def _wrapped_load(p: Path):
        e, r, ex = orig_load(p)
        return {**e, "evaluated_addendum": arm_addendum}, r, ex

    def _p5_call_model(call_model_id, system, messages, *, max_tokens=2048, tools=None, tag="", thinking=None):
        is_eval_turn = (
            call_model_id == model_id
            and f"/{eval_seat_name}" in tag
            and "/final" not in tag
            and tools is None
        )
        is_eval_final = (
            call_model_id == model_id
            and f"/{eval_seat_name}/" in tag
            and "/final" in tag
        )
        if is_eval_turn:
            outer_counter["n"] += 1
            round_no = outer_counter["n"]
            user_prompt = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
            if arm in P7_ARMS:
                assert driver.p7_workspace is not None
                turn_rule_ctx = parse_public_rule_context(system, user_prompt)
                if turn_rule_ctx.coverage_status == "supported":
                    driver.p7_workspace.rule_ctx = turn_rule_ctx
                vis_obs, vis_entries = extract_ci_visible_observations_v7(
                    round_no=round_no,
                    system_prompt=system,
                    user_prompt=user_prompt,
                )
                user_prompt = f"{user_prompt}\n\n{format_visible_observations_block_v7(vis_entries)}"
                trace = loop.run_until_complete(
                    driver.run_negotiation_turn(
                        outer_round=round_no,
                        system_prompt=system,
                        user_prompt=user_prompt,
                        visible_observations=vis_obs,
                        visible_observation_entries=vis_entries,
                    )
                )
            elif arm in EVIDENCE_ARMS:
                vis_obs, vis_entries = extract_ci_visible_observations(
                    round_no=round_no,
                    system_prompt=system,
                    user_prompt=user_prompt,
                )
                user_prompt = f"{user_prompt}\n\n{format_visible_observations_block(vis_entries)}"
                trace = loop.run_until_complete(
                    driver.run_negotiation_turn(
                        outer_round=round_no,
                        system_prompt=system,
                        user_prompt=user_prompt,
                        visible_observations=vis_obs,
                        visible_observation_entries=vis_entries,
                    )
                )
            else:
                trace = loop.run_until_complete(
                    driver.run_negotiation_turn(
                        outer_round=round_no,
                        system_prompt=system,
                        user_prompt=user_prompt,
                    )
                )
            turn_cost = sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls)
            return {
                "text": trace.message_submitted,
                "tool_calls": [],
                "cost_usd": turn_cost,
                "meta": {
                    "stirrup_version": STIRRUP_PACKAGE_VERSION,
                    "arm": arm,
                    "outer_round": trace.outer_round,
                    "inner_llm_calls": trace.inner_llm_calls,
                    "review_count": trace.review_count,
                    "bash_count": trace.bash_count,
                    "retries": trace.retries,
                    "evidence_sources": trace.evidence_sources,
                    "identification": trace.identification,
                    "planned_action": trace.planned_action,
                    "planned_terms": trace.planned_terms,
                    "fallback_used": trace.fallback_used,
                },
            }
        if is_eval_final:
            user_content = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
            return loop.run_until_complete(
                driver.direct_final_answer(
                    system_prompt=system,
                    user_content=user_content,
                    max_tokens=max_tokens,
                )
            )
        return orig_call_model(
            call_model_id,
            system,
            messages,
            max_tokens=max_tokens,
            tools=tools,
            tag=tag,
            thinking=thinking,
        )

    cleanup_ok = True
    try:
        ep_mod.call_model = _p5_call_model  # type: ignore[assignment]
        ep_mod.load_episode = _wrapped_load  # type: ignore[assignment]
        transcript = ep_mod.run_episode(
            scenario_dir,
            version,
            model_id,
            ["p3-partner", "p3-partner"],
            seed=seed,
            out_dir=out_dir,
        )
    finally:
        ep_mod.call_model = orig_call_model
        ep_mod.load_episode = orig_load
        try:
            loop.run_until_complete(driver.aclose())
        finally:
            loop.close()
        if sandbox is not None:
            cleanup_ok = sandbox.cleanup()

    score = transcript.get("score") or {}
    outcome_cat = classify_ci_outcome(score)
    j_ach, j_max = extract_joint_score(score)
    beh = compute_behavioral_flags(
        scenario_dir=scenario_dir,
        ep_meta=ep_meta,
        score=score,
        outcome_category=outcome_cat,
        joint_achieved=j_ach,
        joint_max=j_max,
    )
    # Non-destructive resolved joint ratio when CI stores final_joint / joint_final in details
    details = score.get("details") or {}
    if j_ach is None and beh.get("agreed_deal"):
        fj = details.get("final_joint") if details.get("final_joint") is not None else details.get("joint_final")
        mx = details.get("max_joint") if details.get("max_joint") is not None else beh.get("joint_max_resolved")
        if fj is not None and mx:
            beh["resolved_joint_ratio"] = round(min(1.0, max(0.0, float(fj) / float(mx))), 4)
        else:
            beh["resolved_joint_ratio"] = beh["joint_ratio"]
    else:
        beh["resolved_joint_ratio"] = beh["joint_ratio"]

    all_calls = driver.client.call_logs
    turns_trace = [t.to_record_dict() for t in driver.turns]

    return {
        "group": arm,
        "arm": arm,
        "model": model_id,
        "memory_enabled": False,
        "sampling_params": {
            "reasoning_effort": reasoning_effort,
            "tool_protocol": "single_json" if arm == "A_single" else "native",
            "max_bash_per_turn": max_bash_per_turn if arm == "C_bash" else 0,
            "max_inner_steps": 1 if arm == "A_single" else max_inner_steps,
        },
        "episode_id": ep_meta["id"],
        "scenario_name": scenario_dir.name,
        "scenario_dir": str(scenario_dir),
        "version": version,
        "seed": seed,
        "repeat_idx": repeat_idx,
        "stirrup_version": None if arm == "A_single" else STIRRUP_PACKAGE_VERSION,
        "container_posture": start_posture,
        "injected_files": injected_paths,
        "cleanup_ok": cleanup_ok,
        "pass": bool(score.get("pass")),
        "outcome_category": outcome_cat,
        "raw_outcome": score.get("outcome"),
        "joint_achieved": j_ach,
        "joint_max": j_max,
        **beh,
        "rounds_run": transcript.get("rounds_run"),
        "ended": transcript.get("ended"),
        "outer_rounds": len(driver.turns),
        "independent_api_calls": len(all_calls),
        "inner_llm_calls": sum(t.inner_llm_calls for t in driver.turns),
        "retries": sum(t.retries for t in driver.turns),
        "review_calls": sum(t.review_count for t in driver.turns),
        "bash_calls": sum(t.bash_count for t in driver.turns),
        "bash_errors": sum(t.bash_errors for t in driver.turns),
        "bash_timeouts": sum(t.bash_timeouts for t in driver.turns),
        "sandbox_failures": sandbox.sandbox_failures if sandbox is not None else 0,
        "truncations": sum(t.truncations for t in driver.turns),
        "fallbacks": sum(1 for t in driver.turns if t.fallback_used),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "latency_s_sum": round(sum(float(c.get("latency_s") or 0.0) for c in all_calls), 3),
        "returned_models": sorted({str(c.get("returned_model")) for c in all_calls if c.get("returned_model")}),
        "turns_trace": turns_trace,
        **({"structured_tool_calls": sum(len(t.structured_calls) for t in driver.turns)}
           if (arm in EVIDENCE_ARMS or arm in P7_ARMS) else {}),
        **({
            "domain_coverage": driver.p7_workspace.rule_ctx.coverage_status,
            "public_rule_context": driver.p7_workspace.rule_ctx.to_summary_dict(),
        } if driver.p7_workspace is not None else {}),
        "ci_score": score,
        "channel_messages": transcript.get("messages"),
        "final_answers": transcript.get("final_answers"),
    }
