"""Parallel-safe, resumable episode runner for Phase 9 Sotopia-ToM."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from socialrsi.phase9.dataset import ScenarioSpec
from socialrsi.phase9.env import (
    LLMG0AgentPolicy,
    VANILLA_SKILL_TEXT,
    load_phase9_skill_text,
    run_sotopia_episode,
)
from socialrsi.phase9.evaluator import evaluate_episode
from socialrsi.phase9.llm_client import Phase9LLMClient


def _load_existing_keys(out_path: Path) -> set[str]:
    if not out_path.exists():
        return set()
    keys: set[str] = set()
    for line in out_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if row.get("record_key") and not row.get("fail_fast_aborted", False):
                keys.add(str(row["record_key"]))
        except Exception:
            continue
    return keys


def run_single_scenario(
    scenario: ScenarioSpec,
    *,
    arm: str = "G0_text",
    agent_model: str = "deepseek-v4.1-flash-1017",
    reasoning_effort: str | None = "low",
    judge_model: str = "qwen4-max",
    max_turns: int = 60,
    seed: int = 0,
    skill_path: Path | None = None,
) -> dict[str, Any]:
    """Run one complete Sotopia-ToM episode + fixed evaluation end-to-end with zero global state."""
    t0 = time.perf_counter()
    if arm == "G0_vanilla":
        skill_text = VANILLA_SKILL_TEXT
    else:
        skill_text = load_phase9_skill_text(skill_path)

    agent_llm = Phase9LLMClient(
        model=agent_model,
        reasoning_effort=reasoning_effort,
        temperature=0.7 if reasoning_effort is None else None,
        timeout_s=90.0,
        max_tokens=16384,
    )
    judge_llm = Phase9LLMClient(
        model=judge_model,
        reasoning_effort=None,
        temperature=0.0,
        timeout_s=180.0,
        max_tokens=16384,
    )

    policy = LLMG0AgentPolicy(agent_llm, skill_text=skill_text)
    sim = run_sotopia_episode(scenario, policy, max_turns=max_turns, max_consecutive_failures=3)
    print(
        f"[SIM_DONE] sc{scenario.scenario_id} ({agent_model}) rounds={sim.rounds_completed} "
        f"turns={sim.turns_completed} term={sim.termination_reason} errs={sim.parse_errors} "
        f"agent_cost=${agent_llm.usage_summary()['cost_usd']:.4f}",
        flush=True,
    )
    eval_res = evaluate_episode(sim, judge_llm)
    wall_s = round(time.perf_counter() - t0, 2)

    record_key = f"p9::{arm}::sc{scenario.scenario_id}::{agent_model}::r{reasoning_effort or 'default'}::seed{seed}"
    return {
        "record_key": record_key,
        "arm": arm,
        "scenario_id": scenario.scenario_id,
        "sector": scenario.sector,
        "num_agents": scenario.num_agents,
        "seed": seed,
        "agent_model": agent_model,
        "reasoning_effort": reasoning_effort,
        "judge_model": judge_model,
        "rounds_completed": sim.rounds_completed,
        "turns_completed": sim.turns_completed,
        "max_turns": max_turns,
        "termination_reason": sim.termination_reason,
        "fail_fast_aborted": sim.fail_fast_aborted,
        "parse_errors": sim.parse_errors,
        "parse_error_details": sim.parse_error_details,
        "wall_clock_s": wall_s,
        "agent_usage": agent_llm.usage_summary(),
        "judge_usage": judge_llm.usage_summary(),
        "total_cost_usd": round(
            float(agent_llm.usage_summary()["cost_usd"]) + float(judge_llm.usage_summary()["cost_usd"]),
            6,
        ),
        **eval_res,
        "transcript": [ev.to_dict() for ev in sim.events],
    }


def run_batch(
    scenarios: list[ScenarioSpec],
    *,
    out_path: Path,
    arm: str = "G0_text",
    agent_model: str = "deepseek-v4.1-flash-1017",
    reasoning_effort: str | None = "low",
    judge_model: str = "qwen4-max",
    max_turns: int = 60,
    seed: int = 0,
    workers: int = 4,
    skill_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Run multiple scenarios in parallel with resume-skip and thread-safe atomic JSONL append."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_existing_keys(out_path)
    write_lock = threading.Lock()
    results: list[dict[str, Any]] = []

    pending: list[ScenarioSpec] = []
    for sc in scenarios:
        rk = f"p9::{arm}::sc{sc.scenario_id}::{agent_model}::r{reasoning_effort or 'default'}::seed{seed}"
        if rk in existing:
            print(f"[SKIP] {rk}", flush=True)
        else:
            pending.append(sc)

    if not pending:
        print("All requested scenarios already completed cleanly.", flush=True)
        return []

    def _task(sc: ScenarioSpec) -> dict[str, Any]:
        return run_single_scenario(
            sc,
            arm=arm,
            agent_model=agent_model,
            reasoning_effort=reasoning_effort,
            judge_model=judge_model,
            max_turns=max_turns,
            seed=seed,
            skill_path=skill_path,
        )

    errors: list[tuple[int, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(_task, sc): sc for sc in pending}
        for fut in as_completed(futures):
            sc = futures[fut]
            try:
                res = fut.result()
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {str(exc)[:220]}"
                errors.append((sc.scenario_id, err_msg))
                print(f"[FAIL] sc{sc.scenario_id} ({agent_model}): {err_msg}", flush=True)
                continue
            with write_lock:
                with out_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(res, ensure_ascii=False) + "\n")
            results.append(res)
            m = res["metrics"]
            attr = res["attribution"]["counts"]
            print(
                f"[DONE] {res['record_key']} ({res['sector']}, n={res['num_agents']}) | "
                f"InfoMgmt={m['InfoMgmt']:.3f} DA={m['DA']:.3f} IA={m['IA']:.3f} "
                f"CPV={m['CPV']:.3f} EFF={m['EFF']:.3f} | A/B/C={attr['A']}/{attr['B']}/{attr['C']} | "
                f"turns={res['turns_completed']} errs={res['parse_errors']} "
                f"cost=${res['total_cost_usd']:.4f} t={res['wall_clock_s']}s",
                flush=True,
            )

    if errors:
        raise RuntimeError(f"{len(errors)} scenario(s) failed in run_batch: {errors}")
    return results
