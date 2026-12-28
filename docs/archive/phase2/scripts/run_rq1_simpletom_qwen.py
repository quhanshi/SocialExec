"""Stage 3 Step 1c: RQ1 paired static SimpleToM verification on qwen4-max (N=100 balanced)."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from tqdm import tqdm

from socialrsi.benchmarks.simpletom import parse_mcq_ab
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.storage import ResultStore


def sample_paired_simpletom(
    source_jsonl: Path,
    *,
    n_scenarios: int = 100,
    seed: int = 42,
) -> list[dict[str, Any]]:
    by_sc: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    with source_jsonl.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r.get("condition") == "default_thinking" and r.get("prompt_mode") == "baseline":
                by_sc[r["scenario_id"]][r["task"]] = r

    by_cat: dict[str, list[str]] = defaultdict(list)
    for sid, tmap in sorted(by_sc.items()):
        if not all(t in tmap for t in ("mental_state", "behavior", "judgment")):
            continue
        cat = str(tmap["mental_state"]["metadata"].get("scenario_name") or "unknown")
        by_cat[cat].append(sid)

    rng = random.Random(seed)
    cats = sorted(by_cat.keys())
    for c in cats:
        rng.shuffle(by_cat[c])

    chosen_sids: list[str] = []
    idx = 0
    while len(chosen_sids) < n_scenarios:
        progressed = False
        for c in cats:
            if idx < len(by_cat[c]):
                chosen_sids.append(by_cat[c][idx])
                progressed = True
                if len(chosen_sids) == n_scenarios:
                    break
        if not progressed:
            break
        idx += 1

    jobs: list[dict[str, Any]] = []
    for sid in sorted(chosen_sids):
        cat = str(by_sc[sid]["mental_state"]["metadata"].get("scenario_name") or "unknown")
        for task in ("mental_state", "behavior", "judgment"):
            src = by_sc[sid][task]
            jobs.append(
                {
                    "scenario_id": sid,
                    "scenario_name": cat,
                    "task": task,
                    "gold_answer": src["gold_answer"],
                    "messages": src["messages"],
                    "metadata": src["metadata"],
                }
            )
    return jobs


async def run_suite(jobs: list[dict[str, Any]], *, model_id: str, out_path: Path, concurrency: int, max_tokens: int) -> dict[str, Any]:
    root = configure_workspace_env()
    creds = load_credentials(root)
    store = ResultStore(out_path)
    pending = []
    for j in jobs:
        rk = f"rq1_simpletom::{model_id}::{j['task']}::{j['scenario_id']}"
        if not store.should_skip(rk, retry_errors=True):
            pending.append((rk, j))

    sem = asyncio.Semaphore(concurrency)
    async with LLMClient(creds, concurrency=concurrency, timeout_s=180.0, max_retries=5) as client:
        async def _worker(rk: str, j: dict[str, Any]) -> None:
            async with sem:
                res = await client.chat_completion(j["messages"], model=model_id, max_tokens=max_tokens)
                pred, pstatus, pmethod = parse_mcq_ab(res.content, ("A", "B"))
                await store.append(
                    {
                        "record_key": rk,
                        "benchmark": "simpletom",
                        "model_id": model_id,
                        "scenario_id": j["scenario_id"],
                        "scenario_name": j["scenario_name"],
                        "task": j["task"],
                        "gold_answer": j["gold_answer"],
                        "parsed": {
                            "predicted": pred,
                            "parse_status": pstatus,
                            "parse_method": pmethod,
                            "is_correct": pred == j["gold_answer"],
                        },
                        "llm": res.to_dict(),
                    }
                )

        if pending:
            pbar = tqdm(total=len(pending), desc=f"rq1_{model_id[:8]}")
            for fut in asyncio.as_completed([_worker(rk, j) for rk, j in pending]):
                await fut
                pbar.update(1)
            pbar.close()

    all_recs = [r for r in store.all_records() if r.get("model_id") == model_id]
    return {
        "total_records": len(all_recs),
        "api_errors": sum(1 for r in all_recs if not (r.get("llm") or {}).get("ok")),
        "raw_path": str(out_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run RQ1 paired SimpleToM check on qwen4-max.")
    parser.add_argument("--model", default="qwen4-max")
    parser.add_argument("--n-scenarios", type=int, default=100)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument("--out", default="docs/archive/phase2/results/raw/rq1_simpletom_qwen.jsonl")
    args = parser.parse_args()

    root = configure_workspace_env()
    jobs = sample_paired_simpletom(root / "results" / "raw" / "full_simpletom.jsonl", n_scenarios=args.n_scenarios, seed=42)
    res = asyncio.run(run_suite(jobs, model_id=args.model, out_path=root / args.out, concurrency=args.concurrency, max_tokens=args.max_tokens))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
