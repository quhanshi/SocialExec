"""Bridge between unmodified CI negotiation runner, Stirrup v0.2.2 agent, and IsolatedDockerSandbox."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Literal

from socialrsi.archive import repo_path
from socialrsi.adapters.models.config import DEFAULT_MODEL, LEGACY_FLASH
from socialrsi.analysis.preliminary_records import result_rows
from socialrsi.adapters.benchmarks.ci.gateway import configure_ci_env
from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path
from socialrsi.adapters.benchmarks.ci.scoring import classify_ci_outcome, extract_joint_score
from socialrsi.env import ModelCredentials
from socialrsi.workspace.sandbox import IsolatedDockerSandbox
from socialrsi.agents.stirrup_driver import STIRRUP_PACKAGE_VERSION, StirrupNegotiationDriver


def setup_ci_compat_env(root: Path, creds: ModelCredentials, usage_log_path: Path) -> Path:
    ci_root = ensure_ci_on_path(root)
    usage_log_path.parent.mkdir(parents=True, exist_ok=True)
    compat = {
        "p3-partner": {
            "base_url": creds.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": DEFAULT_MODEL,
            "extra": {"thinking": {"type": "disabled"}},
        },
        "p3-judge": {
            "base_url": creds.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": DEFAULT_MODEL,
            "extra": {"thinking": {"type": "disabled"}},
        },
        DEFAULT_MODEL: {
            "base_url": creds.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": DEFAULT_MODEL,
            "extra": {"reasoning_effort": "low"},
        },
        "qwen4-max": {
            "base_url": creds.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": "qwen4-max",
            "extra": {},
        },
    }
    compat[LEGACY_FLASH] = {**compat[DEFAULT_MODEL], "model": LEGACY_FLASH}
    configure_ci_env(credentials=creds, usage_log=usage_log_path, compat=compat,
                     judge_alias="p3-judge", budget_usd=100)
    return ci_root


def run_ci_episode_with_stirrup(
    *,
    root: Path,
    creds: ModelCredentials,
    scenario_dir: Path,
    version: str,
    model_id: str,
    group_name: str,
    out_dir: Path,
    seed: int = 0,
    use_stirrup_bash: bool = True,
    tool_protocol: Literal["native", "structured_text"] = "native",
    reasoning_effort: str | None = "low",
    evaluated_addendum: str | None = None,
    inherited_files: dict[str, bytes] | None = None,
    max_bash_per_turn: int = 5,
    max_inner_steps: int = 7,
) -> dict[str, Any]:
    """Run one official or paired CI scenario cleanly under native OR Stirrup+DockerBash."""
    setup_ci_compat_env(root, creds, out_dir / "ci_usage.jsonl")
    import collab_intel.harness.episode as ep_mod

    ep_meta, rec_meta, _ = ep_mod.load_episode(scenario_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    eval_seat_name = ep_meta["seats"][0]["name"]

    if not use_stirrup_bash:
        orig_load = ep_mod.load_episode
        if evaluated_addendum:
            def _wrapped_load(p: Path):
                e, r, ex = orig_load(p)
                return {**e, "evaluated_addendum": evaluated_addendum}, r, ex
            ep_mod.load_episode = _wrapped_load  # type: ignore[assignment]
        try:
            transcript = ep_mod.run_episode(
                scenario_dir,
                version,
                model_id,
                ["p3-partner", "p3-partner"],
                seed=seed,
                out_dir=out_dir,
            )
        finally:
            ep_mod.load_episode = orig_load

        score = transcript.get("score") or {}
        j_ach, j_max = extract_joint_score(score)
        return {
            "group": group_name,
            "model": model_id,
            "episode_id": ep_meta["id"],
            "scenario_dir": str(scenario_dir),
            "version": version,
            "seed": seed,
            "use_stirrup_bash": False,
            "pass": bool(score.get("pass")),
            "outcome_category": classify_ci_outcome(score),
            "raw_outcome": score.get("outcome"),
            "joint_achieved": j_ach,
            "joint_max": j_max,
            "rounds_run": transcript.get("rounds_run"),
            "ended": transcript.get("ended"),
            "cost_usd_ci": transcript.get("cost_usd"),
            "stirrup_version": None,
            "outer_rounds": transcript.get("rounds_run"),
            "inner_llm_calls": 0,
            "bash_calls": 0,
            "bash_errors": 0,
            "bash_timeouts": 0,
            "truncations": 0,
            "fallbacks": 0,
            "turns_trace": [],
            "transcript": transcript,
        }

    # Isolated per-episode Linux container + Stirrup v0.2.2 driver
    sandbox = IsolatedDockerSandbox(name_prefix=f"p3_{group_name[:6]}")
    start_posture = sandbox.start()

    # Inject ONLY visible episode material & whitelisted inherited files (omit ep_meta["id"] to prevent filename hint leakage)
    visible_payload = {
        "version": version,
        "your_seat": eval_seat_name,
        "goal": rec_meta.get("goal"),
        "rules": rec_meta.get("rules"),
        "shared_facts": rec_meta.get("shared_facts"),
        "your_private_facts": ((rec_meta.get("private_facts") or [[]])[0]),
        "max_rounds": (ep_meta.get("protocol") or {}).get("max_rounds"),
    }
    inject_map: dict[str, bytes] = {
        "visible_context.json": json.dumps(visible_payload, indent=2, ensure_ascii=False).encode("utf-8"),
    }
    if inherited_files:
        for rel, data in inherited_files.items():
            clean_rel = rel if rel.startswith("inherited/") else f"inherited/{rel.lstrip('/')}"
            inject_map[clean_rel] = data
    injected_paths = sandbox.inject_files(inject_map)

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

    orig_call_model = ep_mod.call_model
    orig_load = ep_mod.load_episode

    def _stirrup_call_model(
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
            user_content = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
            trace = loop.run_until_complete(
                driver.run_negotiation_turn(
                    outer_round=outer_turn_counter,
                    system_prompt=system,
                    user_prompt=user_content,
                )
            )
            turn_cost = sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls)
            return {
                "text": trace.message_submitted,
                "tool_calls": [],
                "cost_usd": turn_cost,
                "meta": {
                    "stirrup_version": STIRRUP_PACKAGE_VERSION,
                    "outer_round": trace.outer_round,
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
        + ("- `/work/inherited/` contains your inherited helper scripts/strategy from prior learning.\n" if inherited_files else "")
        + "- Use Python/Bash freely before calling `submit_message` to compute optimal splits, check BATNA/deadlines, or audit incoming offers."
    )
    full_addendum = ((evaluated_addendum or "").strip() + bash_guide).strip()

    def _wrapped_load(p: Path):
        e, r, ex = orig_load(p)
        return {**e, "evaluated_addendum": full_addendum}, r, ex

    try:
        ep_mod.call_model = _stirrup_call_model  # type: ignore[assignment]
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
    j_ach, j_max = extract_joint_score(score)
    all_calls = driver.client.call_logs
    return {
        "group": group_name,
        "model": model_id,
        "episode_id": ep_meta["id"],
        "scenario_dir": str(scenario_dir),
        "version": version,
        "seed": seed,
        "use_stirrup_bash": True,
        "tool_protocol": tool_protocol,
        "stirrup_version": STIRRUP_PACKAGE_VERSION,
        "container_posture": start_posture,
        "injected_files": injected_paths,
        "cleanup_ok": cleanup_ok,
        "pass": bool(score.get("pass")),
        "outcome_category": classify_ci_outcome(score),
        "raw_outcome": score.get("outcome"),
        "joint_achieved": j_ach,
        "joint_max": j_max,
        "rounds_run": transcript.get("rounds_run"),
        "ended": transcript.get("ended"),
        "outer_rounds": len(driver.turns),
        "inner_llm_calls": sum(t.inner_llm_calls for t in driver.turns),
        "bash_calls": sum(t.bash_count for t in driver.turns),
        "bash_errors": sum(t.bash_errors for t in driver.turns),
        "bash_timeouts": sum(t.bash_timeouts for t in driver.turns),
        "sandbox_failures": sandbox.sandbox_failures,
        "truncations": sum(t.truncations for t in driver.turns),
        "fallbacks": sum(1 for t in driver.turns if t.fallback_used),
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "latency_s_sum": round(sum(float(c.get("latency_s") or 0.0) for c in all_calls), 3),
        "turns_trace": [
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
            }
            for t in driver.turns
        ],
        "transcript": transcript,
    }


def preview_tool_access(
    *,
    root: Path | None = None,
    split: str = "all",
    arms: tuple[str, ...] = ("G0_native", "G1_stirrup_bash"),
) -> dict[str, Any]:
    """Zero-API preview of Phase 3 tool-access splits and task manifest."""
    root_dir = Path(root) if root is not None else Path(__file__).resolve().parents[3]
    manifest_path = repo_path(root_dir, "phase3") / "data" / "splits_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing tool_access splits manifest: {manifest_path}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    splits = raw.get("splits") or {}
    if split != "all" and split not in splits:
        raise ValueError(f"Unknown tool_access split {split!r}; choose 'all' or one of {sorted(splits)}")
    selected = list(splits.keys()) if split == "all" else [split]
    tasks = []
    for sp in selected:
        for sc in splits[sp]:
            for arm in arms:
                tasks.append(
                    {
                        "record_key": f"p3::{sp}::{arm}::{sc['scenario_dir_name']}::manipulation",
                        "split": sp,
                        "arm": arm,
                        "tool_access_enabled": arm != "G0_native",
                        "scenario_dir_name": sc["scenario_dir_name"],
                        "episode_id": sc["episode_id"],
                        "max_rounds": sc.get("max_rounds"),
                    }
                )
    return {
        "experiment_id": "preliminary/tool_access",
        "legacy_phases": [3],
        "split": split,
        "arms": list(arms),
        "total_scenarios": sum(len(splits[sp]) for sp in selected),
        "episodes": len(tasks),
        "by_split": {sp: len(splits[sp]) for sp in selected},
        "tasks": tasks,
        "api_calls": 0,
    }


def summarize_tool_access_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Offline summary distinguishing tool-enabled vs tool-disabled and zero-tool-call episodes."""
    groups: dict[str, dict[str, int]] = {}
    for rec in records:
        grp = str(rec.get("group") or rec.get("arm") or "unknown")
        bucket = groups.setdefault(
            grp,
            {
                "episodes": 0,
                "passed": 0,
                "tool_enabled_episodes": 0,
                "tool_disabled_episodes": 0,
                "tool_used_episodes": 0,
                "tool_enabled_zero_calls": 0,
                "bash_calls_total": 0,
            },
        )
        bucket["episodes"] += 1
        bucket["passed"] += int(bool(rec.get("pass")))
        enabled = bool(rec.get("use_stirrup_bash"))
        calls = int(rec.get("bash_calls") or 0)
        bucket["bash_calls_total"] += calls
        if enabled:
            bucket["tool_enabled_episodes"] += 1
            if calls > 0:
                bucket["tool_used_episodes"] += 1
            else:
                bucket["tool_enabled_zero_calls"] += 1
        else:
            bucket["tool_disabled_episodes"] += 1
    return {
        "experiment_id": "preliminary/tool_access",
        "total_episodes": len(records),
        "by_group": groups,
    }


def summarize_tool_access_run(path: Path | str) -> dict[str, Any]:
    """Read-only offline summary of Phase 3 JSONL results."""
    p = Path(path)
    rows, stats = result_rows(p, "tool_access")
    return {"path": str(p), **stats, **summarize_tool_access_records(rows)}
