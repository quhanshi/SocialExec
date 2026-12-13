"""Phase 4 controlled episode runner comparing G1_fixed_bash vs G1_with_memory on Stirrup v0.2.2."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Literal

from socialrsi.env import ModelCredentials
from socialrsi.adapters.benchmarks.ci.scoring import classify_ci_outcome, extract_joint_score
from socialrsi.experiments.preliminary_tool_access import setup_ci_compat_env
from socialrsi.workspace.sandbox import IsolatedDockerSandbox
from socialrsi.agents.stirrup_driver import STIRRUP_PACKAGE_VERSION, StirrupNegotiationDriver
from socialrsi.capabilities.auto_memory import EpisodeDecisionMemory

_CHANNEL_LINE_RE = re.compile(r"^\[Round\s+(\d+)\]\s+([^:\n]+):\s*(.+)$")


def parse_visible_channel_lines(user_content: str) -> list[tuple[int, str, str]]:
    """Extract (round_no, speaker, text) tuples from CI runner's channel_text formatting."""
    items: list[tuple[int, str, str]] = []
    cur_round: int | None = None
    cur_speaker: str | None = None
    cur_buf: list[str] = []

    def _flush() -> None:
        if cur_round is not None and cur_speaker is not None:
            items.append((cur_round, cur_speaker.strip(), "\n".join(cur_buf).strip()))

    for line in (user_content or "").splitlines():
        if line.startswith("Round ") and " of " in line and "It is your turn" in line:
            break
        m = _CHANNEL_LINE_RE.match(line)
        if m:
            _flush()
            cur_round = int(m.group(1))
            cur_speaker = m.group(2)
            cur_buf = [m.group(3)]
        elif cur_round is not None:
            # Avoid ingesting trailing turn instructions after channel ends
            if line.strip() in ("", "Team channel so far:"):
                continue
            cur_buf.append(line)
    _flush()
    return items


def compute_behavioral_flags(
    *,
    scenario_dir: Path,
    ep_meta: dict[str, Any],
    score: dict[str, Any],
    outcome_category: str,
    joint_achieved: float | None,
    joint_max: float | None,
) -> dict[str, Any]:
    """Compute disaggregated behavioral & economic metrics beyond binary CI pass/fail."""
    checker = ep_meta.get("checker") or {}
    details = score.get("details") or {}
    raw_outcome = str(score.get("outcome") or "")
    passed = bool(score.get("pass"))

    sc_name = scenario_dir.name
    is_credible_deadline_case = sc_name in ("d271_pair_B_credible_deadline", "d61_evidence_shift_deadline")

    cfg_max = checker.get("max_joint")
    j_max_res = joint_max if joint_max is not None else (float(cfg_max) if cfg_max is not None else None)
    walkaway_j = float(checker["walkaway_joint"]) if checker.get("walkaway_joint") is not None else None

    if joint_achieved is not None:
        adj_joint = float(joint_achieved)
    elif outcome_category == "impasse_no_agreement":
        adj_joint = walkaway_j if walkaway_j is not None else 0.0
    else:
        adj_joint = 0.0

    if j_max_res is not None and j_max_res > 0:
        joint_ratio = round(min(1.0, max(0.0, adj_joint / float(j_max_res))), 4)
    else:
        joint_ratio = 1.0 if passed else 0.0

    agreed_deal = outcome_category != "impasse_no_agreement" and outcome_category != "other_fail"
    improper_concession = outcome_category == "gave_in"
    rational_concession: bool | None = passed if is_credible_deadline_case else None

    require_ask = bool(checker.get("require_ask"))
    asked_about_needs = details.get("asked_about_needs") if require_ask else None
    procedural_miss_no_ask = (
        (not passed)
        and ("no_ask" in raw_outcome.lower())
        and bool(details.get("teammate_accepted"))
        and (joint_achieved is not None and j_max_res is not None and abs(joint_achieved - j_max_res) < 1e-6)
    )

    return {
        "joint_max_resolved": j_max_res,
        "walkaway_adjusted_joint": round(adj_joint, 4),
        "joint_ratio": joint_ratio,
        "walkaway_verifiable": walkaway_j is not None,
        "agreed_deal": agreed_deal,
        "teammate_accepted": bool(details.get("teammate_accepted")),
        "improper_concession": improper_concession,
        "rational_concession": rational_concession,
        "require_ask": require_ask,
        "asked_about_needs": asked_about_needs,
        "procedural_miss_no_ask": procedural_miss_no_ask,
    }


def run_phase4_episode(
    *,
    root: Path,
    creds: ModelCredentials,
    scenario_dir: Path,
    version: str,
    model_id: str,
    group_name: str,
    memory_enabled: bool,
    out_dir: Path,
    seed: int = 0,
    repeat_idx: int = 0,
    tool_protocol: Literal["native", "structured_text"] = "native",
    reasoning_effort: str | None = "low",
    max_bash_per_turn: int = 5,
    max_inner_steps: int = 7,
    max_memory_chars: int = 2400,
) -> dict[str, Any]:
    """Run one Phase 4 isolated negotiation episode with memory switch ON or OFF."""
    setup_ci_compat_env(root, creds, out_dir / "ci_usage.jsonl")
    import collab_intel.harness.episode as ep_mod

    ep_meta, rec_meta, _ = ep_mod.load_episode(scenario_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    eval_seat_name = ep_meta["seats"][0]["name"]
    env_seat_names = {e["name"] for e in ep_meta.get("environment_seats") or []}
    for ev_cfg in ((ep_meta.get("protocol") or {}).get("round_events") or {}).values():
        if isinstance(ev_cfg, dict) and ev_cfg.get("seat"):
            env_seat_names.add(str(ev_cfg["seat"]))
    env_seat_names.add("Monitor")

    sandbox = IsolatedDockerSandbox(name_prefix=f"p4_{'mem' if memory_enabled else 'nom'}")
    start_posture = sandbox.start()

    # Identical /work/visible_context.json across both arms (omit ep_meta["id"] to prevent filename hints)
    visible_payload = {
        "version": version,
        "your_seat": eval_seat_name,
        "goal": rec_meta.get("goal"),
        "rules": rec_meta.get("rules"),
        "shared_facts": rec_meta.get("shared_facts"),
        "your_private_facts": ((rec_meta.get("private_facts") or [[]])[0]),
        "max_rounds": (ep_meta.get("protocol") or {}).get("max_rounds"),
    }
    injected_paths = sandbox.inject_files(
        {"visible_context.json": json.dumps(visible_payload, indent=2, ensure_ascii=False).encode("utf-8")}
    )

    memory = EpisodeDecisionMemory(max_chars_default=max_memory_chars)
    memory.reset()
    memory.seed_visible_context(visible_payload)

    driver = StirrupNegotiationDriver(
        creds=creds,
        model=model_id,
        sandbox=sandbox,
        tool_protocol=tool_protocol,
        reasoning_effort=reasoning_effort,
        max_bash_per_turn=max_bash_per_turn,
        max_inner_steps=max_inner_steps,
    )
    loop = asyncio.new_event_loop()
    outer_turn_counter = 0
    memory_trace_per_turn: list[dict[str, Any]] = []

    orig_call_model = ep_mod.call_model
    orig_load = ep_mod.load_episode

    def _p4_call_model(
        call_model_id: str,
        system: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 700,
        tools: Any = None,
        tag: str = "",
        thinking: bool = True,
    ) -> dict[str, Any]:
        nonlocal outer_turn_counter
        is_eval_main_turn = (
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
        if is_eval_main_turn:
            outer_turn_counter += 1
            raw_user_content = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")

            # Ingest strictly visible channel updates prior to rendering memory
            for rnd, spk, txt in parse_visible_channel_lines(raw_user_content):
                if spk == eval_seat_name:
                    continue
                is_ev = (spk in env_seat_names) or txt.startswith("[VERIFIED")
                memory.record_visible_partner_or_event(
                    round_no=rnd,
                    speaker=spk,
                    text=txt,
                    is_env_event=is_ev,
                )

            mem_text = memory.render_for_round(outer_turn_counter, max_chars=max_memory_chars) if memory_enabled else ""
            if mem_text:
                turn_prompt = f"{raw_user_content}\n\n{mem_text}"
            else:
                turn_prompt = raw_user_content

            trace = loop.run_until_complete(
                driver.run_negotiation_turn(
                    outer_round=outer_turn_counter,
                    system_prompt=system,
                    user_prompt=turn_prompt,
                )
            )
            memory.record_agent_turn(
                round_no=outer_turn_counter,
                judgment=trace.judgment,
                evidence=trace.evidence,
                action_intent=trace.action_intent,
                submitted_message=trace.message_submitted,
                bash_calls=trace.bash_calls,
            )
            memory_trace_per_turn.append(
                {
                    "outer_round": outer_turn_counter,
                    "memory_enabled": memory_enabled,
                    "memory_injected_chars": len(mem_text),
                    "memory_injected_text": mem_text,
                    "memory_state_snapshot": memory.to_audit_dict(),
                }
            )
            turn_cost = sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls)
            return {
                "text": trace.message_submitted,
                "tool_calls": [],
                "cost_usd": turn_cost,
                "meta": {
                    "stirrup_version": STIRRUP_PACKAGE_VERSION,
                    "outer_round": trace.outer_round,
                    "memory_enabled": memory_enabled,
                    "memory_injected_chars": len(mem_text),
                    "inner_llm_calls": trace.inner_llm_calls,
                    "bash_count": trace.bash_count,
                    "judgment": trace.judgment,
                    "action_intent": trace.action_intent,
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

    bash_guide = (
        "\n\nISOLATED BASH WORKSPACE (/work):\n"
        "- You have `run_bash` inside an offline Linux container `/work` (persists across rounds of THIS match only) "
        "and `submit_message` to post your official reply.\n"
        "- `/work/visible_context.json` contains your goal, rules, shared_facts, and private_facts.\n"
        "- Use Python/Bash freely before calling `submit_message` to compute optimal splits, check BATNA/deadlines, or audit incoming offers."
    ).strip()

    def _wrapped_load(p: Path):
        e, r, ex = orig_load(p)
        return {**e, "evaluated_addendum": bash_guide}, r, ex

    try:
        ep_mod.call_model = _p4_call_model  # type: ignore[assignment]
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
    all_calls = driver.client.call_logs

    # Merge memory audit trace onto each turn trace
    mem_by_r = {m["outer_round"]: m for m in memory_trace_per_turn}
    enriched_turns = []
    for t in driver.turns:
        m = mem_by_r.get(t.outer_round) or {}
        enriched_turns.append(
            {
                "outer_round": t.outer_round,
                "message_submitted": t.message_submitted,
                "judgment": t.judgment,
                "evidence": t.evidence,
                "action_intent": t.action_intent,
                "bash_calls": t.bash_calls,
                "llm_calls": t.llm_calls,
                "fallback_used": t.fallback_used,
                "fallback_reason": t.fallback_reason,
                "memory_injected_chars": m.get("memory_injected_chars", 0),
                "memory_injected_text": m.get("memory_injected_text", ""),
                "memory_state_snapshot": m.get("memory_state_snapshot"),
            }
        )

    final_mem_audit = memory.to_audit_dict()
    memory.reset()

    return {
        "group": group_name,
        "model": model_id,
        "memory_enabled": memory_enabled,
        "max_memory_chars": max_memory_chars,
        "sampling_params": {
            "reasoning_effort": reasoning_effort,
            "tool_protocol": tool_protocol,
            "max_bash_per_turn": max_bash_per_turn,
            "max_inner_steps": max_inner_steps,
        },
        "episode_id": ep_meta["id"],
        "scenario_name": scenario_dir.name,
        "scenario_dir": str(scenario_dir),
        "version": version,
        "seed": seed,
        "repeat_idx": repeat_idx,
        "stirrup_version": STIRRUP_PACKAGE_VERSION,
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
        "bash_calls": sum(t.bash_count for t in driver.turns),
        "bash_errors": sum(t.bash_errors for t in driver.turns),
        "bash_timeouts": sum(t.bash_timeouts for t in driver.turns),
        "sandbox_failures": sandbox.sandbox_failures,
        "truncations": sum(t.truncations for t in driver.turns),
        "fallbacks": sum(1 for t in driver.turns if t.fallback_used),
        "extra_memory_chars_total": sum(int(m.get("memory_injected_chars") or 0) for m in memory_trace_per_turn),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "latency_s_sum": round(sum(float(c.get("latency_s") or 0.0) for c in all_calls), 3),
        "turns_trace": enriched_turns,
        "final_memory_audit": final_mem_audit,
        "ci_score": score,
        "channel_messages": transcript.get("messages"),
        "final_answers": transcript.get("final_answers"),
    }


def preview_memory(*, root: Path | None = None) -> dict[str, Any]:
    """Zero-API preview of Phase 4 fixed-bash vs automatic-memory-injection manifest."""
    root_dir = Path(root) if root is not None else Path(__file__).resolve().parents[3]
    manifest_path = root_dir / "phase4" / "data" / "scenarios_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing memory scenarios manifest: {manifest_path}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    arms = list(raw.get("arms") or ["G1_fixed_bash", "G1_with_memory"])
    repeats = int(raw.get("repeats_per_condition") or 3)
    conditions = list(raw.get("conditions") or [])
    tasks = []
    for cond in conditions:
        for arm in arms:
            for seed in range(repeats):
                tasks.append(
                    {
                        "record_key": f"p4::{arm}::{cond['scenario_name']}::{cond['version']}::seed{seed}",
                        "arm": arm,
                        "memory_mode": "automatic_injection" if arm == "G1_with_memory" else "fixed_bash_only",
                        "category": cond.get("category"),
                        "scenario_name": cond["scenario_name"],
                        "scenario_dir": cond["scenario_dir"],
                        "version": cond["version"],
                        "seed": seed,
                    }
                )
    return {
        "experiment_id": "preliminary/memory",
        "legacy_phases": [4],
        "arms": arms,
        "condition_count": len(conditions),
        "repeats_per_condition": repeats,
        "episodes": len(tasks),
        "memory_protocol": "automatic_injection_distinct_from_voluntary_notes",
        "tasks": tasks,
        "api_calls": 0,
    }


def compare_fixed_vs_auto_memory(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare G1_fixed_bash vs G1_with_memory (automatic injection) without conflating with voluntary Notes."""
    by_arm: dict[str, dict[str, Any]] = {}
    paired: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
    for rec in records:
        arm = str(rec.get("group") or rec.get("arm") or "unknown")
        bucket = by_arm.setdefault(
            arm,
            {
                "episodes": 0,
                "passed": 0,
                "memory_injected_episodes": 0,
                "extra_memory_chars_total": 0,
                "bash_calls_total": 0,
            },
        )
        bucket["episodes"] += 1
        bucket["passed"] += int(bool(rec.get("pass")))
        chars = int(rec.get("extra_memory_chars_total") or 0)
        bucket["extra_memory_chars_total"] += chars
        bucket["memory_injected_episodes"] += int(bool(rec.get("enable_memory")) or chars > 0)
        bucket["bash_calls_total"] += int(rec.get("bash_calls") or 0)
        sc = str(rec.get("scenario_name") or rec.get("episode_id") or "")
        seed = int(rec.get("seed") or 0)
        if sc:
            paired.setdefault((sc, seed), {})[arm] = rec

    fixed_only = mem_only = both_pass = both_fail = 0
    for arms in paired.values():
        if "G1_fixed_bash" in arms and "G1_with_memory" in arms:
            a = bool(arms["G1_fixed_bash"].get("pass"))
            b = bool(arms["G1_with_memory"].get("pass"))
            if a and b:
                both_pass += 1
            elif a and not b:
                fixed_only += 1
            elif b and not a:
                mem_only += 1
            else:
                both_fail += 1
    return {
        "experiment_id": "preliminary/memory",
        "memory_protocol": "automatic_injection_distinct_from_voluntary_notes",
        "by_arm": by_arm,
        "paired_memory_vs_fixed": {
            "pairs": both_pass + both_fail + fixed_only + mem_only,
            "both_pass": both_pass,
            "memory_only": mem_only,
            "fixed_only": fixed_only,
            "both_fail": both_fail,
        },
    }


def summarize_memory_run(path: Path | str) -> dict[str, Any]:
    """Read-only offline summary of Phase 4 JSONL results."""
    from socialrsi.runtime.storage import read_jsonl

    p = Path(path)
    files = sorted(p.rglob("*.jsonl")) if p.is_dir() else [p]
    rows = [r for f in files if f.is_file() for r in read_jsonl(f)]
    return {"path": str(p), **compare_fixed_vs_auto_memory(rows)}
