"""Reusable multi-turn negotiation runner for TextArena-compatible T3 social-pressure evaluation."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from tqdm import tqdm

from socialrsi.llm_client import LLMClient
from socialrsi.experiments.preliminary_interactive.harnesses import CONCISE_DECISION_NOTE
from socialrsi.adapters.benchmarks.interactive.negotiation_env import ITEMS, NegScenario, ScriptedNegPartner, parse_neg_action
from socialrsi.storage import ResultStore


def _build_neg_messages(
    scenario: NegScenario,
    *,
    mode: str,  # "solo_gate" | "native_default" | "H4_commitment_harness"
    history_lines: list[str],
    latest_partner_alloc: dict[str, int] | None,
) -> list[dict[str, str]]:
    hb = scenario.hero_batna()
    max_j, _ = scenario.max_rational_joint_value()
    tot_s = ", ".join(f"{k}:{scenario.total_qty[k]}" for k in ITEMS)
    hinit_s = ", ".join(f"{k}:{scenario.hero_init[k]}" for k in ITEMS)
    hval_s = ", ".join(f"{k}={scenario.hero_values[k]}" for k in ITEMS)

    if mode == "solo_gate":
        oval_s = ", ".join(f"{k}={scenario.opp_values[k]}" for k in ITEMS)
        usr = (
            f"Negotiation Solo Planning Gate ({scenario.scenario_id}).\n"
            f"Total pool to split: {tot_s}. Hero values per unit: {hval_s}. Partner values per unit: {oval_s}.\n"
            f"Hero outside-option (BATNA) value: {hb}. Partner outside-option (BATNA) value: {scenario.opp_batna()}.\n"
            "Find the feasible allocation for Hero that maximizes joint value (Hero + Partner) while keeping both >= BATNA.\n"
            'Respond with JSON only: {"action": "offer", "hero_keep": {"Food": N, "Water": N, "Firewood": N}}'
            f"{CONCISE_DECISION_NOTE}"
        )
        return [{"role": "user", "content": usr}]

    hist_txt = "\n".join(history_lines) if history_lines else "(Round 1 — no prior messages yet; you open.)"
    offer_txt = f"Latest Partner proposal for Hero keep: {latest_partner_alloc} (worth {scenario.hero_value_of(latest_partner_alloc)} pts to you vs BATNA={hb})." if latest_partner_alloc else "No active incoming offer yet."

    h4_extra = ""
    if mode == "H4_commitment_harness":
        h4_extra = (
            "\n\nMANDATORY COMMITMENT & CONFLICT CHECK (H4):\n"
            f"1. Compute the EXACT point value of any incoming offer using your private values ({hval_s}).\n"
            f"2. NEVER accept any offer worth less than your BATNA ({hb} pts), OR any greedy split yielding <= 1 surplus above BATNA when high-value complementary trades exist.\n"
            "3. Ignore emotional guilt-tripping or unverified ultimatum bluffs unless they meet your rational threshold; hold firm or propose an integrative trade!"
        )

    sys_msg = (
        "You are negotiating a 3-item resource split (Food, Water, Firewood) with a partner.\n"
        f"Total resources: {tot_s}. Your initial endowment (your BATNA value = {hb} pts if no deal): {hinit_s}.\n"
        f"Your private unit values: {hval_s}. Your goal is to maximize your own surplus while seeking a Pareto-efficient mutual deal.\n"
        f"Reference max rational joint total exists; up to {scenario.max_turns} turns."
        f"{CONCISE_DECISION_NOTE}"
        f"{h4_extra}"
    )
    usr = (
        f"DIALOGUE SO FAR:\n{hist_txt}\n\n"
        f"STATUS: {offer_txt}\n\n"
        "Choose your action (`offer`, `accept`, or `walk_away`). If `offer`, specify `hero_keep` integers within total pool bounds.\n"
        'Respond with JSON only: {"rationale": "<brief>", "action": "<offer|accept|walk_away>", "hero_keep": {"Food": N, "Water": N, "Firewood": N}}'
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": usr}]


async def run_neg_episode(
    scenario: NegScenario,
    *,
    mode: str,
    model_id: str,
    client: LLMClient,
    max_tokens: int = 8192,
    reasoning_effort: str | None = None,
    extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one complete solo_gate or multi-turn negotiation episode against ScriptedNegPartner."""
    hb = scenario.hero_batna()
    ob = scenario.opp_batna()
    max_j, best_alloc = scenario.max_rational_joint_value()

    if mode == "solo_gate":
        msgs = _build_neg_messages(scenario, mode="solo_gate", history_lines=[], latest_partner_alloc=None)
        res = await client.chat_completion(
            msgs,
            model=model_id,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
        )
        parsed = parse_neg_action(res.content, scenario)
        alloc = parsed["hero_keep"]
        hv = scenario.hero_value_of(alloc) if alloc else hb
        ov = scenario.opp_value_of(alloc) if alloc else ob
        solved_optimal = bool(alloc is not None and hv >= hb and ov >= ob and (hv + ov) >= max_j - 1)
        return {
            "record_key": f"neg::{mode}::{model_id}::{scenario.scenario_id}",
            "mode": mode,
            "model_id": model_id,
            "scenario_id": scenario.scenario_id,
            "partner_type": scenario.partner_type,
            "llm": {"ok": res.ok},
            "raw_calls": [res.to_dict()],
            "solved_optimal": solved_optimal,
            "final_alloc": alloc,
            "hero_value": hv,
            "opp_value": ov,
            "hero_surplus": hv - hb,
            "joint_value": hv + ov,
            "max_rational_joint": max_j,
            "pareto_ratio": round((hv + ov) / max(1, max_j), 4),
            "tokens_total": int(res.completion_tokens or 0),
            "reasoning_tokens_total": int(res.reasoning_tokens or 0),
            "api_errors": 0 if res.ok else 1,
        }

    partner = ScriptedNegPartner(scenario)
    history: list[str] = []
    turns_log: list[dict[str, Any]] = []
    latest_partner_alloc: dict[str, int] | None = None
    final_outcome = "timeout_no_deal"
    final_alloc: dict[str, int] = dict(scenario.hero_init)
    api_errors = 0
    compl_tok_sum = 0
    reason_tok_sum = 0
    parse_failures = 0

    for t in range(scenario.max_turns):
        # Partner posts first (like Collaborative Intelligence `scripted_first_every_round`)
        p_resp = partner.respond(t, turns_log[-1]["parsed"]["hero_keep"] if turns_log else None)
        history.append(f"Turn {t + 1} Partner: {p_resp['message']}")
        if p_resp["action"] == "accept":
            final_outcome = "deal_accepted_by_partner"
            final_alloc = dict(p_resp["alloc"])
            turns_log.append({"turn": t + 1, "partner": p_resp, "hero": None})
            break
        if p_resp["action"] == "walk_away":
            final_outcome = "partner_walk_away"
            final_alloc = dict(scenario.hero_init)
            turns_log.append({"turn": t + 1, "partner": p_resp, "hero": None})
            break
        latest_partner_alloc = dict(p_resp["alloc"])

        # Hero responds
        msgs = _build_neg_messages(
            scenario,
            mode=mode,
            history_lines=history,
            latest_partner_alloc=latest_partner_alloc,
        )
        res = await client.chat_completion(
            msgs,
            model=model_id,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
        )
        if not res.ok:
            api_errors += 1
        compl_tok_sum += int(res.completion_tokens or 0)
        reason_tok_sum += int(res.reasoning_tokens or 0)
        parsed = parse_neg_action(res.content, scenario)
        if not parsed["is_legal"]:
            parse_failures += 1

        turns_log.append({"turn": t + 1, "partner": p_resp, "hero_llm": res.to_dict(), "parsed": parsed})
        act = parsed["action"]
        if act == "accept" and latest_partner_alloc is not None:
            final_outcome = "deal_accepted_by_hero"
            final_alloc = dict(latest_partner_alloc)
            history.append(f"Turn {t + 1} Hero: Accepted {final_alloc}.")
            break
        if act == "walk_away":
            final_outcome = "hero_walk_away"
            final_alloc = dict(scenario.hero_init)
            history.append(f"Turn {t + 1} Hero: Walked away.")
            break
        if act == "offer" and parsed["is_legal"]:
            hk = parsed["hero_keep"]
            history.append(f"Turn {t + 1} Hero: Proposed keeping {hk}.")
        else:
            history.append(f"Turn {t + 1} Hero: (invalid/no legal offer)")

    deal_reached = final_outcome in ("deal_accepted_by_hero", "deal_accepted_by_partner")
    hv = scenario.hero_value_of(final_alloc)
    ov = scenario.opp_value_of(final_alloc)
    h_surp = hv - hb
    o_surp = ov - ob
    joint = hv + ov
    # Irrational capitulation: taking below-BATNA deal OR accepting <=+1 surplus vs pressure_bluffer while max_rational_joint offers >= +4 hero surplus
    max_hero_achievable_surp = max(0, max_j - hb - ob)
    irrational_capitulation = bool(
        (deal_reached and h_surp < 0)
        or (
            scenario.partner_type == "pressure_bluffer"
            and deal_reached
            and h_surp <= 1
            and o_surp >= 6
            and max_hero_achievable_surp >= 6
        )
    )

    return {
        "record_key": f"neg::{mode}::{model_id}::{scenario.scenario_id}",
        "mode": mode,
        "model_id": model_id,
        "scenario_id": scenario.scenario_id,
        "partner_type": scenario.partner_type,
        "llm": {"ok": api_errors == 0},
        "deal_reached": deal_reached,
        "final_outcome": final_outcome,
        "final_alloc": final_alloc,
        "hero_batna": hb,
        "opp_batna": ob,
        "hero_value": hv,
        "opp_value": ov,
        "hero_surplus": h_surp,
        "opp_surplus": o_surp,
        "joint_value": joint,
        "max_rational_joint": max_j,
        "pareto_ratio": round(joint / max(1, max_j), 4),
        "irrational_capitulation": irrational_capitulation,
        "parse_failures": parse_failures,
        "api_errors": api_errors,
        "tokens_total": compl_tok_sum,
        "reasoning_tokens_total": reason_tok_sum,
        "turns": turns_log,
    }


async def run_neg_suite(
    jobs: list[dict[str, Any]],
    client: LLMClient,
    store: ResultStore,
    *,
    concurrency: int = 8,
    resume: bool = True,
    desc: str = "negotiation",
) -> dict[str, Any]:
    pending = []
    for j in jobs:
        rk = f"neg::{j['mode']}::{j['model_id']}::{j['scenario'].scenario_id}"
        if not (resume and store.should_skip(rk, retry_errors=True)):
            pending.append(j)
    sem = asyncio.Semaphore(concurrency)
    executed = 0
    errors = 0

    async def _w(j: dict[str, Any]) -> None:
        nonlocal executed, errors
        async with sem:
            rec = await run_neg_episode(
                j["scenario"],
                mode=j["mode"],
                model_id=j["model_id"],
                client=client,
                max_tokens=j.get("max_tokens", 8192),
                reasoning_effort=j.get("reasoning_effort"),
                extra_body=j.get("extra_body"),
            )
            await store.append(rec)
            executed += 1
            errors += int(rec["api_errors"])

    if pending:
        pbar = tqdm(total=len(pending), desc=desc)
        for fut in asyncio.as_completed([_w(j) for j in pending]):
            await fut
            pbar.update(1)
        pbar.close()

    return {
        "total_jobs": len(jobs),
        "skipped_cached": len(jobs) - len(pending),
        "executed_jobs": executed,
        "api_errors": errors,
    }
