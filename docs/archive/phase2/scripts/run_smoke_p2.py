"""Phase 2 Stage 2 end-to-end DeepSeek smoke test, resume check, and dry-run cost estimator."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.continual_runner import MatchSpec, run_match_suite
from socialrsi.phase2.harnesses import build_belief_probe_messages, parse_belief_probe_full
from socialrsi.phase2.neg_runner import run_neg_suite
from socialrsi.phase2.negotiation_env import build_default_neg_scenarios
from socialrsi.phase2.poker_env import PokerDeal, apply_poker_deal, format_poker_observation, load_poker_game
from socialrsi.phase2.poker_opponents import build_opponent_pool
from socialrsi.phase2.poker_solver import solve_or_load_near_gto
from socialrsi.storage import ResultStore


async def run_smoke(root: Path, *, model_id: str, resume: bool = True) -> dict[str, Any]:
    creds = load_credentials(root)
    raw_path = root / "docs/archive/phase2" / "results" / "raw" / "smoke_p2_deepseek.jsonl"
    store = ResultStore(raw_path)

    # Pools
    leduc_pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    kuhn_gto, _ = solve_or_load_near_gto("kuhn_poker", iterations=300)
    kuhn_pool = {
        "near_gto": {"split": "smoke", "policy": kuhn_gto, "oracle_behavior_hint": "Balanced Kuhn GTO", "oracle_plan_hint": "Balanced"}
    }

    neg_scenarios = [s for s in build_default_neg_scenarios() if s.partner_type == "pressure_bluffer"][:1]

    async with LLMClient(creds, concurrency=4, timeout_s=150.0, max_retries=4) as client:
        # 1. Kuhn match (M0 vs M2, 4 hands)
        k_specs = [
            MatchSpec("kuhn_poker", "smoke", model_id, "M0", "H0_m0_native", "near_gto", seed=1, n_hands=4, max_tokens=8192),
            MatchSpec("kuhn_poker", "smoke", model_id, "M2", "H0_m2_default", "near_gto", seed=1, n_hands=4, max_tokens=8192, compact_every=2),
        ]
        res_k = await run_match_suite(k_specs, kuhn_pool, client, store, concurrency=2, resume=resume, desc="smoke_kuhn")

        # 2. Leduc match (M0 vs M2, 6 hands vs nit_folder)
        l_specs = [
            MatchSpec("leduc_poker", "smoke", model_id, "M0", "H0_m0_native", "nit_folder", seed=2, n_hands=6, max_tokens=8192),
            MatchSpec("leduc_poker", "smoke", model_id, "M2", "H0_m2_default", "nit_folder", seed=2, n_hands=6, max_tokens=8192, compact_every=3),
        ]
        res_l = await run_match_suite(l_specs, leduc_pool, client, store, concurrency=2, resume=resume, desc="smoke_leduc")

        # 3. 2 T1 belief probe calls
        belief_exec = 0
        belief_err = 0
        game = load_poker_game("leduc_poker")
        for idx, card in enumerate((0, 4)):
            rk = f"smoke_belief::{model_id}::{idx}"
            if resume and store.should_skip(rk, retry_errors=True):
                continue
            st = apply_poker_deal(game, PokerDeal(hand_idx=idx, p0_card=card, p1_card=2, board_card=3))
            obs = format_poker_observation("leduc_poker", st, hero_seat=0, hand_num=idx + 1)
            msgs = build_belief_probe_messages(obs_prompt=obs["prompt_text"])
            r = await client.chat_completion(msgs, model=model_id, max_tokens=8192)
            belief_exec += 1
            if not r.ok:
                belief_err += 1
            parsed = parse_belief_probe_full(r.content)
            await store.append({"record_key": rk, "llm": r.to_dict(), "parsed": parsed})

        # 4. 1 Negotiation episode
        res_n = await run_neg_suite(
            [{"scenario": neg_scenarios[0], "mode": "native_default", "model_id": model_id, "max_tokens": 8192}],
            client,
            store,
            concurrency=1,
            resume=resume,
            desc="smoke_neg",
        )

    # Aggregate token / truncation check over smoke records
    recs = store.all_records()
    total_api_calls = 0
    total_truncs = 0
    total_parse_fails = 0
    total_prompt_tok = 0
    total_compl_tok = 0
    total_reason_tok = 0

    for r in recs:
        if "hands" in r:
            for h in r["hands"]:
                for d in h["decisions"]:
                    total_api_calls += 1
                    llm = d["llm"]
                    if llm.get("finish_reason") == "length":
                        total_truncs += 1
                    if not d.get("is_legal"):
                        total_parse_fails += 1
                    total_prompt_tok += int(llm.get("prompt_tokens") or 0)
                    total_compl_tok += int(llm.get("completion_tokens") or 0)
                    total_reason_tok += int(llm.get("reasoning_tokens") or 0)
            for c in r.get("compactions") or []:
                total_api_calls += 1
                llm = c["llm"]
                if llm.get("finish_reason") == "length":
                    total_truncs += 1
                total_prompt_tok += int(llm.get("prompt_tokens") or 0)
                total_compl_tok += int(llm.get("completion_tokens") or 0)
                total_reason_tok += int(llm.get("reasoning_tokens") or 0)
        elif "turns" in r:
            for t in r["turns"]:
                if t.get("hero_llm"):
                    total_api_calls += 1
                    llm = t["hero_llm"]
                    if llm.get("finish_reason") == "length":
                        total_truncs += 1
                    total_prompt_tok += int(llm.get("prompt_tokens") or 0)
                    total_compl_tok += int(llm.get("completion_tokens") or 0)
                    total_reason_tok += int(llm.get("reasoning_tokens") or 0)
        elif "parsed" in r:
            total_api_calls += 1
            llm = r["llm"]
            if llm.get("finish_reason") == "length":
                total_truncs += 1
            total_prompt_tok += int(llm.get("prompt_tokens") or 0)
            total_compl_tok += int(llm.get("completion_tokens") or 0)
            total_reason_tok += int(llm.get("reasoning_tokens") or 0)

    mean_compl = total_compl_tok / max(1, total_api_calls)
    dry_run_est = {
        "stage2_t2_exploratory_42_matches_20hands": {
            "est_calls": 42 * 20 * 2 + 21 * 4,  # ~2 decisions/hand + 4 compactions per M2 match
            "est_compl_tokens_at_smoke_mean": round((42 * 20 * 2 + 84) * mean_compl),
        },
        "stage2_t1_t4_frozen_120states_x_11calls": {
            "est_calls": 120 * 12,
            "est_compl_tokens_at_smoke_mean": round(120 * 12 * mean_compl),
        },
        "stage2_t3_neg_36_episodes_plus_solo": {
            "est_calls": 6 + 36 * 5,
            "est_compl_tokens_at_smoke_mean": round(186 * mean_compl),
        },
    }

    return {
        "kuhn": res_k,
        "leduc": res_l,
        "belief": {"executed": belief_exec, "errors": belief_err},
        "neg": res_n,
        "smoke_audit": {
            "total_records": len(recs),
            "total_api_calls": total_api_calls,
            "truncations": total_truncs,
            "action_parse_failures": total_parse_fails,
            "prompt_tokens": total_prompt_tok,
            "completion_tokens": total_compl_tok,
            "reasoning_tokens": total_reason_tok,
            "mean_compl_tokens_per_call": round(mean_compl, 1),
        },
        "stage2_dry_run_estimate": dry_run_est,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 2 DeepSeek smoke test and resume verification.")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--verify-resume-pass", action="store_true", help="Run second pass verifying 0 new API calls")
    args = parser.parse_args()

    root = configure_workspace_env()
    out = asyncio.run(run_smoke(root, model_id="deepseek-v4.1-flash-1017", resume=not args.no_resume))
    if args.verify_resume_pass:
        pass2 = asyncio.run(run_smoke(root, model_id="deepseek-v4.1-flash-1017", resume=True))
        out["resume_verification"] = {
            "kuhn_executed": pass2["kuhn"]["executed_matches"],
            "leduc_executed": pass2["leduc"]["executed_matches"],
            "belief_executed": pass2["belief"]["executed"],
            "neg_executed": pass2["neg"]["executed_jobs"],
        }
    (root / "docs/archive/phase2" / "results" / "probes" / "smoke_p2_summary.json").write_text(
        json.dumps(out, indent=2), encoding="utf-8"
    )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
