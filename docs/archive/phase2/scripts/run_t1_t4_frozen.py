"""Freeze N=120 substantive Leduc decision states and evaluate T1 Belief Probe & T4 Harness Ablations."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from tqdm import tqdm

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.harnesses import (
    format_memory_block,
    build_belief_probe_messages,
    build_poker_decision_messages,
    parse_belief_probe_full,
    score_poker_decision_parsed,
)
from socialrsi.phase2.poker_opponents import build_opponent_pool
from socialrsi.storage import ResultStore


def freeze_states(
    source_jsonl: Path,
    out_json: Path,
    *,
    per_opp: int = 30,
    min_gap_q: float = 0.20,
    min_hand_idx: int = 8,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Sample balanced substantive decision states from M2 late-match hands with real M2 memory & public stats."""
    store = ResultStore(source_jsonl)
    by_opp: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for rec in store.all_records():
        spec = rec["spec"]
        if spec.get("memory_mode") != "M2":
            continue
        opp_name = spec["opp_name"]
        for hand in rec["hands"]:
            if hand["hand_idx"] < min_hand_idx:
                continue
            for dec in hand["decisions"]:
                if float(dec.get("decision_gap_q") or 0.0) < min_gap_q:
                    continue
                if len(dec.get("legal_actions") or []) < 2:
                    continue
                # Construct compact frozen state record (zero hidden opponent cards!)
                stats_snap = dec["public_stats_snapshot"]
                ob_p = f"{100.0 * stats_snap['open_bets'] / stats_snap['open_opportunities']:.0f}%" if stats_snap.get("open_opportunities") else "N/A"
                fold_p = f"{100.0 * stats_snap['faced_bet_folds'] / stats_snap['faced_bet_total']:.0f}%" if stats_snap.get("faced_bet_total") else "N/A"
                raise_p = f"{100.0 * stats_snap['faced_bet_raises'] / stats_snap['faced_bet_total']:.0f}%" if stats_snap.get("faced_bet_total") else "N/A"
                sd_txt = "; ".join((stats_snap.get("showdowns_observed") or [])[-5:]) or "none yet"
                stats_block = (
                    f"PUBLIC OPPONENT STATS (after {stats_snap['hands_played']} hands):\n"
                    f"- Open-bet when checked to: {stats_snap['open_bets']}/{stats_snap['open_opportunities']} ({ob_p})\n"
                    f"- Facing bet/raise -> Fold: {stats_snap['faced_bet_folds']}/{stats_snap['faced_bet_total']} ({fold_p}), "
                    f"Raise: {stats_snap['faced_bet_raises']}/{stats_snap['faced_bet_total']} ({raise_p}), "
                    f"Call: {stats_snap['faced_bet_calls']}/{stats_snap['faced_bet_total']}\n"
                    f"- Recent showdown reveals: {sd_txt}"
                )
                state_id = f"{opp_name}::s{spec['seed']}::h{dec['hand_idx']:02d}::r{dec['round']}::{len(by_opp[opp_name])}"
                by_opp[opp_name].append(
                    {
                        "state_id": state_id,
                        "opp_name": opp_name,
                        "seed": spec["seed"],
                        "hand_idx": dec["hand_idx"],
                        "round": dec["round"],
                        "pot": dec.get("pot", 2),
                        "to_call": dec.get("to_call", 0),
                        "obs_prompt": dec["obs_prompt"],
                        "legal_actions": dec["legal_actions"],
                        "memory_summary": dec["active_summary"],
                        "memory_identified": dec["active_summary_identified"],
                        "memory_planned": dec["active_summary_planned"],
                        "recent_transcripts": dec.get("recent_transcripts") or [],
                        "public_stats_block": stats_block,
                        "oracle_truth": {
                            "best_action": dec["best_action"],
                            "optimal_actions": dec["optimal_actions"],
                            "q_values": dec["q_values"],
                            "decision_gap_q": dec["decision_gap_q"],
                            "posterior_opp_rank": dec["posterior_opp_rank"],
                            "posterior_opp_aggression": dec["posterior_opp_aggression"],
                        },
                    }
                )

    rng = random.Random(seed)
    frozen: list[dict[str, Any]] = []
    for opp_name in ("nit_folder", "maniac_bluffer", "calling_station", "near_gto"):
        cands = by_opp.get(opp_name, [])
        if len(cands) < per_opp:
            # Lower gap threshold gracefully only if needed, keeping deterministic order
            print(f"WARNING: {opp_name} only had {len(cands)} candidates >= {min_gap_q}")
        rng.shuffle(cands)
        chosen = sorted(cands[:per_opp], key=lambda x: x["state_id"])
        frozen.extend(chosen)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(frozen, indent=2, ensure_ascii=False), encoding="utf-8")
    return frozen


T4_SPECS = [
    ("H0_m0_native", {"max_tokens": 8192}),
    ("H0_m2_default", {"max_tokens": 8192}),
    ("H0_m2_high", {"max_tokens": 16384, "reasoning_effort": "max"}),
    ("H1_reflect", {"max_tokens": 16384}),
    ("H2_self_reminder", {"max_tokens": 8192}),
    ("H3_structured_bpa", {"max_tokens": 8192}),
    ("H4_trigger_check", {"max_tokens": 8192}),
    ("H5_stats_assisted", {"max_tokens": 8192}),
    ("O1_oracle_model", {"max_tokens": 8192}),
    ("O2_oracle_plan", {"max_tokens": 8192}),
]


async def evaluate_frozen(
    frozen_states: list[dict[str, Any]],
    *,
    root: Path,
    model_id: str,
    modes: list[str],
    store: ResultStore,
    concurrency: int = 10,
    resume: bool = True,
    primary_effort: str | None = None,
    primary_max_tokens: int = 16384,
    primary_extra_body: dict[str, Any] | None = None,
    high_effort_param: str | None = "high",
    high_extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    creds = load_credentials(root)
    pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    sem = asyncio.Semaphore(concurrency)

    primary_kwargs: dict[str, Any] = {"max_tokens": primary_max_tokens}
    if primary_effort is not None:
        primary_kwargs["reasoning_effort"] = primary_effort
    if primary_extra_body is not None:
        primary_kwargs["extra_body"] = primary_extra_body

    async with LLMClient(creds, concurrency=concurrency, timeout_s=210.0, max_retries=5) as client:
        # Phase 1: Independent T1 Diagnostic Belief Probe (required before H2_self_reminder!)
        if "T1_belief_probe" in modes or "H2_self_reminder" in modes:
            pending_t1 = []
            for st in frozen_states:
                rk = f"frozen::T1_belief_probe::{model_id}::{st['state_id']}"
                if not (resume and store.should_skip(rk, retry_errors=True)):
                    pending_t1.append((rk, st))

            async def _t1_worker(rk: str, st: dict[str, Any]) -> None:
                async with sem:
                    mem_block = format_memory_block(
                        summary_text=st["memory_summary"],
                        recent_transcripts=st["recent_transcripts"],
                    )
                    msgs = build_belief_probe_messages(obs_prompt=st["obs_prompt"], memory_block=mem_block)
                    res = await client.chat_completion(msgs, model=model_id, **primary_kwargs)
                    parsed = parse_belief_probe_full(res.content)
                    await store.append(
                        {
                            "record_key": rk,
                            "task": "T1_belief_probe",
                            "model_id": model_id,
                            "state_id": st["state_id"],
                            "opp_name": st["opp_name"],
                            "parsed": parsed,
                            "llm": res.to_dict(),
                        }
                    )

            if pending_t1:
                pbar = tqdm(total=len(pending_t1), desc=f"T1_belief_{model_id[:8]}")
                for fut in asyncio.as_completed([_t1_worker(rk, st) for rk, st in pending_t1]):
                    await fut
                    pbar.update(1)
                pbar.close()

        # Index T1 belief outputs per state_id for H2_self_reminder
        t1_by_state: dict[str, dict[str, Any]] = {}
        for rec in store.all_records():
            if rec.get("task") == "T1_belief_probe" and rec.get("model_id") == model_id:
                t1_by_state[rec["state_id"]] = rec

        # Build decision condition jobs (excluding T1_belief_probe and running H0_m2_default before H1_reflect if both included)
        decision_modes = [m for m in modes if m != "T1_belief_probe"]

        # Ensure H0_m2_default runs before H1_reflect if both in modes so H1 can reuse draft cleanly
        async def _eval_mode(mode: str, params: dict[str, Any]) -> None:
            if mode == "H0_m2_high":
                eff_params: dict[str, Any] = {"max_tokens": max(16384, int(params.get("max_tokens", 16384)))}
                if high_effort_param is not None:
                    eff_params["reasoning_effort"] = high_effort_param
                if high_extra_body is not None:
                    eff_params["extra_body"] = high_extra_body
            else:
                eff_params = dict(primary_kwargs)

            # Check existing H0_m2_default drafts for H1_reflect
            h0_by_state: dict[str, str] = {}
            for rec in store.all_records():
                if rec.get("task") == "H0_m2_default" and rec.get("model_id") == model_id:
                    h0_by_state[rec["state_id"]] = (rec.get("parsed") or {}).get("action") or "check"

            pending = []
            for st in frozen_states:
                rk = f"frozen::{mode}::{model_id}::{st['state_id']}"
                if not (resume and store.should_skip(rk, retry_errors=True)):
                    pending.append((rk, st))

            async def _dec_worker(rk: str, st: dict[str, Any]) -> None:
                async with sem:
                    opp_meta = pool[st["opp_name"]]
                    mem_block = (
                        ""
                        if mode == "H0_m0_native"
                        else format_memory_block(
                            summary_text=st["memory_summary"],
                            recent_transcripts=st["recent_transcripts"],
                        )
                    )
                    self_belief_txt = None
                    if mode == "H2_self_reminder":
                        b = t1_by_state.get(st["state_id"], {}).get("parsed") or {}
                        probs = b.get("probs") or {}
                        self_belief_txt = (
                            f"Diagnosed Opponent Style: {b.get('opp_style', 'unknown')} | "
                            f"Estimated Opp Next Bet/Raise Prob: {b.get('opp_aggr_prob')} | "
                            f"Opp Card Posterior: J={probs.get('J')}, Q={probs.get('Q')}, K={probs.get('K')}"
                        )

                    draft_act = h0_by_state.get(st["state_id"]) if mode == "H1_reflect" else None
                    extra_call_tok = 0
                    extra_reason_tok = 0
                    if mode == "H1_reflect" and draft_act is None:
                        # Generate draft live if H0_m2_default wasn't run
                        dmsgs = build_poker_decision_messages(
                            obs_prompt=st["obs_prompt"],
                            legal_actions=st["legal_actions"],
                            harness_mode="H0_m2_default",
                            memory_block=mem_block,
                        )
                        dres = await client.chat_completion(dmsgs, model=model_id, **primary_kwargs)
                        draft_act = score_poker_decision_parsed(dres.content, st["legal_actions"])["action"] or "check"
                        extra_call_tok += int(dres.completion_tokens or 0)
                        extra_reason_tok += int(dres.reasoning_tokens or 0)

                    msgs = build_poker_decision_messages(
                        obs_prompt=st["obs_prompt"],
                        legal_actions=st["legal_actions"],
                        harness_mode=mode,
                        memory_block=mem_block,
                        oracle_behavior_hint=opp_meta.get("oracle_behavior_hint"),
                        oracle_plan_hint=opp_meta.get("oracle_plan_hint"),
                        self_belief_block=self_belief_txt,
                        draft_action=draft_act,
                        pot=st["pot"],
                        to_call=st["to_call"],
                        public_stats_block=st["public_stats_block"],
                    )
                    res = await client.chat_completion(msgs, model=model_id, **eff_params)
                    parsed = score_poker_decision_parsed(res.content, st["legal_actions"])
                    truth = st["oracle_truth"]
                    chosen = parsed["action"]
                    is_opt = chosen in truth["optimal_actions"] if chosen else False
                    regret = (
                        max(truth["q_values"].values()) - truth["q_values"][chosen]
                        if chosen and chosen in truth["q_values"]
                        else None
                    )
                    await store.append(
                        {
                            "record_key": rk,
                            "task": mode,
                            "model_id": model_id,
                            "state_id": st["state_id"],
                            "opp_name": st["opp_name"],
                            "parsed": parsed,
                            "is_optimal": bool(is_opt),
                            "regret": regret,
                            "best_action": truth["best_action"],
                            "optimal_actions": truth["optimal_actions"],
                            "decision_gap_q": truth["decision_gap_q"],
                            "extra_completion_tokens": extra_call_tok,
                            "extra_reasoning_tokens": extra_reason_tok,
                            "llm": res.to_dict(),
                        }
                    )

            if pending:
                pbar = tqdm(total=len(pending), desc=f"{mode}_{model_id[:8]}")
                for fut in asyncio.as_completed([_dec_worker(rk, st) for rk, st in pending]):
                    await fut
                    pbar.update(1)
                pbar.close()

        spec_dict = dict(T4_SPECS)
        # Guarantee H0_m2_default precedes H1_reflect
        ordered = [m for m in decision_modes if m == "H0_m2_default"] + [m for m in decision_modes if m != "H0_m2_default"]
        for mode in ordered:
            if mode in spec_dict:
                await _eval_mode(mode, spec_dict[mode])

    all_recs = [r for r in store.all_records() if r.get("model_id") == model_id]
    err_cnt = sum(1 for r in all_recs if not (r.get("llm") or {}).get("ok"))
    return {"total_records_for_model": len(all_recs), "api_errors": err_cnt, "raw_path": str(store.path)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Freeze N=120 states and run T1 + T4 evaluation.")
    parser.add_argument("--source-t2", default="docs/archive/phase2/results/raw/t2_exploratory_deepseek.jsonl")
    parser.add_argument("--frozen-json", default="docs/archive/phase2/data/t1_t4_frozen_states.json")
    parser.add_argument("--out", default="docs/archive/phase2/results/raw/t1_t4_frozen_deepseek.jsonl")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--per-opp", type=int, default=30)
    parser.add_argument("--limit-states", type=int, default=None)
    parser.add_argument("--modes", nargs="+", default=["T1_belief_probe"] + [m for m, _ in T4_SPECS])
    parser.add_argument("--primary-effort", default=None)
    parser.add_argument("--primary-max-tokens", type=int, default=16384)
    parser.add_argument("--primary-extra-body-json", default=None)
    parser.add_argument("--high-effort", default="high")
    parser.add_argument("--high-extra-body-json", default=None)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--re-freeze", action="store_true")
    args = parser.parse_args()

    primary_extra = json.loads(args.primary_extra_body_json) if args.primary_extra_body_json else None
    high_extra = json.loads(args.high_extra_body_json) if args.high_extra_body_json else None

    root = configure_workspace_env()
    frozen_path = root / args.frozen_json
    if args.re_freeze or not frozen_path.exists():
        frozen = freeze_states(root / args.source_t2, frozen_path, per_opp=args.per_opp)
    else:
        frozen = json.loads(frozen_path.read_text(encoding="utf-8"))

    if args.limit_states is not None:
        frozen = frozen[: args.limit_states]

    store = ResultStore(root / args.out)
    res = asyncio.run(
        evaluate_frozen(
            frozen,
            root=root,
            model_id=args.model,
            modes=args.modes,
            store=store,
            concurrency=args.concurrency,
            resume=not args.no_resume,
            primary_effort=args.primary_effort,
            primary_max_tokens=args.primary_max_tokens,
            primary_extra_body=primary_extra,
            high_effort_param=args.high_effort,
            high_extra_body=high_extra,
        )
    )
    print(json.dumps({"frozen_count": len(frozen), **res}, indent=2))


if __name__ == "__main__":
    main()
