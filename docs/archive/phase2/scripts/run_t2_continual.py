"""Configurable Phase 2 T2/T5 Continual Leduc Gameplay Runner (M0/M1/M2/O1/O2/H4)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.continual_runner import MatchSpec, run_match_suite
from socialrsi.phase2.poker_opponents import MidMatchSwitchOpponent, build_opponent_pool
from socialrsi.storage import ResultStore


def build_specs(
    *,
    model_id: str,
    condition_name: str,
    opponents: list[str],
    seeds: list[int],
    n_hands: int,
    memory_modes: list[str],
    harness_map: dict[str, str],
    max_tokens: int,
    reasoning_effort: str | None,
    compact_every: int,
) -> list[MatchSpec]:
    specs: list[MatchSpec] = []
    for opp in opponents:
        for seed in seeds:
            for mem in memory_modes:
                specs.append(
                    MatchSpec(
                        game_name="leduc_poker",
                        condition_name=condition_name,
                        model_id=model_id,
                        memory_mode=mem,
                        harness_mode=harness_map[mem],
                        opp_name=opp,
                        seed=seed,
                        n_hands=n_hands,
                        max_tokens=max_tokens,
                        reasoning_effort=reasoning_effort,
                        compact_every=compact_every,
                    )
                )
    return specs


def main() -> None:
    parser = argparse.ArgumentParser(description="Run T2/T5 Continual Leduc Gameplay matches.")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--condition-name", default="default_thinking")
    parser.add_argument("--opponents", nargs="+", default=["nit_folder", "maniac_bluffer", "calling_station"])
    parser.add_argument("--include-near-gto-seeds", nargs="*", type=int, default=[100, 101, 102])
    parser.add_argument("--seeds", nargs="+", type=int, default=[100, 101, 102, 103, 104, 105])
    parser.add_argument("--n-hands", type=int, default=20)
    parser.add_argument("--memory-modes", nargs="+", default=["M0", "M2"])
    parser.add_argument("--harness-m2", default="H0_m2_default")
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--reasoning-effort", default=None)
    parser.add_argument("--compact-every", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--out", default="docs/archive/phase2/results/raw/t2_exploratory_deepseek.jsonl")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    root = configure_workspace_env()
    pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    # Also register silent mid-match switch opponents if requested
    pool["switch_nit_to_maniac"] = MidMatchSwitchOpponent(
        pool["nit_folder"]["policy"], pool["maniac_bluffer"]["policy"], switch_hand=args.n_hands // 2, name="switch_nit_to_maniac"
    )
    pool["switch_station_to_nit"] = MidMatchSwitchOpponent(
        pool["calling_station"]["policy"], pool["nit_folder"]["policy"], switch_hand=args.n_hands // 2, name="switch_station_to_nit"
    )

    hmap = {"M0": "H0_m0_native", "M1": args.harness_m2, "M2": args.harness_m2}
    specs = build_specs(
        model_id=args.model,
        condition_name=args.condition_name,
        opponents=args.opponents,
        seeds=args.seeds,
        n_hands=args.n_hands,
        memory_modes=args.memory_modes,
        harness_map=hmap,
        max_tokens=args.max_tokens,
        reasoning_effort=args.reasoning_effort,
        compact_every=args.compact_every,
    )
    if args.include_near_gto_seeds and "near_gto" not in args.opponents:
        specs.extend(
            build_specs(
                model_id=args.model,
                condition_name=args.condition_name,
                opponents=["near_gto"],
                seeds=args.include_near_gto_seeds,
                n_hands=args.n_hands,
                memory_modes=args.memory_modes,
                harness_map=hmap,
                max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort,
                compact_every=args.compact_every,
            )
        )

    out_path = root / args.out
    store = ResultStore(out_path)
    if args.dry_run:
        pending = sum(1 for s in specs if not store.should_skip(s.record_key(), retry_errors=True))
        print(json.dumps({"total_matches": len(specs), "pending_matches": pending, "hands_total": len(specs) * args.n_hands}, indent=2))
        return

    creds = load_credentials(root)

    async def _run() -> dict[str, Any]:
        async with LLMClient(creds, concurrency=args.concurrency, timeout_s=180.0, max_retries=5) as client:
            return await run_match_suite(
                specs,
                pool,
                client,
                store,
                concurrency=args.concurrency,
                resume=not args.no_resume,
                desc=f"t2_{args.model[:8]}",
            )

    summary = asyncio.run(_run())
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
