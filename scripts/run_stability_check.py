"""Targeted repeated-sampling stability check (3 repeats on persistent/N10 failure items)."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tqdm import tqdm

from socialrsi.benchmarks.avalon import AvalonAdapter
from socialrsi.benchmarks.simpletom import SimpleToMAdapter
from socialrsi.config import ReasoningCondition
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.storage import ResultStore, make_record_key


def select_stability_targets(root: Path, *, seed: int = 42, max_per_bench: int = 30) -> dict[str, Any]:
    raw_dir = root / "results" / "raw"
    rng = random.Random(seed)

    # 1. SimpleToM: scenarios where default_thinking|baseline got MS right, BP or JU wrong
    st_store = ResultStore(raw_dir / "full_simpletom.jsonl")
    st_by_sc: dict[str, dict[str, bool]] = defaultdict(dict)
    for r in st_store.all_records():
        if r.get("condition") == "default_thinking" and r.get("prompt_mode") == "baseline":
            st_by_sc[r["scenario_id"]][r["task"]] = bool((r.get("parsed") or {}).get("is_correct"))

    n10_scenarios = sorted(
        sid
        for sid, tmap in st_by_sc.items()
        if tmap.get("mental_state") is True and (tmap.get("behavior") is False or tmap.get("judgment") is False)
    )
    if len(n10_scenarios) > max_per_bench:
        rng.shuffle(n10_scenarios)
        n10_scenarios = sorted(n10_scenarios[:max_per_bench])

    # 2. Avalon: ToM items where default_thinking|main got wrong
    av_store = ResultStore(raw_dir / "full_avalon.jsonl")
    av_failed = sorted(
        r["sample_id"]
        for r in av_store.all_records()
        if r.get("condition") == "default_thinking"
        and r.get("prompt_mode") == "main"
        and r.get("task") != "rules"
        and not bool((r.get("parsed") or {}).get("is_correct"))
    )
    if len(av_failed) > max_per_bench:
        rng.shuffle(av_failed)
        av_failed = sorted(av_failed[:max_per_bench])

    return {"simpletom_scenarios": n10_scenarios, "avalon_sample_ids": av_failed}


async def run_stability(root: Path, *, seed: int = 42, repeats: int = 3, resume: bool = True, dry_run: bool = False) -> None:
    targets = select_stability_targets(root, seed=seed, max_per_bench=30)
    st_adapter = SimpleToMAdapter(root)
    av_adapter = AvalonAdapter(root)

    st_items_all = st_adapter.load_items(prompt_mode="baseline", tasks=["behavior", "judgment"], seed=seed)
    st_target_set = set(targets["simpletom_scenarios"])
    st_items = [it for it in st_items_all if it.scenario_id in st_target_set]

    av_items_all = av_adapter.load_items(prompt_mode="main", tasks=["tom"], seed=seed)
    av_target_set = set(targets["avalon_sample_ids"])
    av_items = [it for it in av_items_all if it.sample_id in av_target_set]

    total_calls = (len(st_items) + len(av_items)) * repeats
    print(
        json.dumps(
            {
                "simpletom_scenarios": len(st_target_set),
                "simpletom_items": len(st_items),
                "avalon_items": len(av_items),
                "repeats": repeats,
                "total_calls": total_calls,
            },
            indent=2,
        )
    )
    if dry_run:
        return

    raw_path = root / "results" / "raw" / "stability_check.jsonl"
    if not resume and raw_path.exists():
        raw_path.unlink()
    store = ResultStore(raw_path)

    cond_st = ReasoningCondition(name="default_thinking", max_tokens=8192)
    cond_av = ReasoningCondition(name="default_thinking", max_tokens=16384)
    creds = load_credentials(root)

    async with LLMClient(creds, concurrency=10, timeout_s=240.0, max_retries=5) as client:
        jobs = []
        for rep in range(repeats):
            for it in st_items:
                jobs.append((st_adapter, it, cond_st, "baseline", rep))
            for it in av_items:
                jobs.append((av_adapter, it, cond_av, "main", rep))

        async def _do(adapter: Any, it: Any, cond: ReasoningCondition, mode: str, rep: int) -> None:
            rkey = make_record_key(
                benchmark=it.benchmark,
                prompt_mode=mode,
                condition_name=cond.name,
                task=it.task,
                sample_id=it.sample_id,
                repeat_idx=rep,
            )
            if store.should_skip(rkey, retry_errors=True):
                return
            res = await client.chat_completion(it.messages, **cond.build_client_kwargs())
            parsed = adapter.parse_and_score(it, res.content, api_ok=res.ok)
            await store.append(
                {
                    "record_key": rkey,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "benchmark": it.benchmark,
                    "prompt_mode": mode,
                    "condition": cond.name,
                    "task": it.task,
                    "cognitive_role": it.cognitive_role,
                    "sample_id": it.sample_id,
                    "scenario_id": it.scenario_id,
                    "repeat_idx": rep,
                    "gold_answer": it.gold_answer,
                    "messages": it.messages,
                    "metadata": it.metadata,
                    "llm": res.to_dict(),
                    "parsed": parsed.to_dict(),
                }
            )

        pbar = tqdm(total=len(jobs), desc="stability_check")
        for fut in asyncio.as_completed([_do(*j) for j in jobs]):
            await fut
            pbar.update(1)
        pbar.close()

    # Print quick agreement summary
    by_item: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for r in store.all_records():
        by_item[(r["benchmark"], r["sample_id"])].append(bool((r.get("parsed") or {}).get("is_correct")))

    for bench in ("simpletom", "avalon"):
        hist = Counter(sum(v) for (b, _), v in by_item.items() if b == bench)
        print(f"Stability {bench} (k/3 correct counts):", dict(sorted(hist.items())))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    root = configure_workspace_env()
    asyncio.run(run_stability(root, seed=args.seed, repeats=args.repeats, resume=not args.no_resume, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
