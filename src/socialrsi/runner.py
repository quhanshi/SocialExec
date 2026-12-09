"""Unified async experiment runner with dry-run estimator and checkpoint resume."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tqdm import tqdm

from socialrsi.benchmarks.avalon import AvalonAdapter
from socialrsi.benchmarks.base import BenchmarkAdapter, EvalItem
from socialrsi.benchmarks.simpletom import SimpleToMAdapter
from socialrsi.benchmarks.tombench import ToMBenchAdapter
from socialrsi.config import BenchmarkSpec, ExperimentConfig, ReasoningCondition
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMCallResult, LLMClient
from socialrsi.storage import ResultStore, make_record_key


def get_adapter(benchmark: str, root: Path) -> BenchmarkAdapter:
    adapters: dict[str, BenchmarkAdapter] = {
        "simpletom": SimpleToMAdapter(root),
        "avalon": AvalonAdapter(root),
        "tombench": ToMBenchAdapter(root),
    }
    if benchmark not in adapters:
        raise ValueError(f"Unsupported benchmark: {benchmark}")
    return adapters[benchmark]


def _collect_prior_ms_predictions(
    store: ResultStore,
    *,
    condition_name: str,
    repeat_idx: int,
    source_prompt_mode: str = "baseline",
) -> dict[str, str | None]:
    """Read prior mental_state predictions from store for SimpleToM self_reminder."""
    preds: dict[str, str | None] = {}
    for rec in store.all_records():
        if (
            rec.get("benchmark") == "simpletom"
            and rec.get("task") == "mental_state"
            and rec.get("condition") == condition_name
            and rec.get("repeat_idx", 0) == repeat_idx
            and rec.get("prompt_mode") == source_prompt_mode
        ):
            parsed = rec.get("parsed") or {}
            if parsed.get("parse_status") == "ok":
                preds[rec["scenario_id"]] = parsed.get("predicted")
    return preds


def estimate_plan(config: ExperimentConfig, root: Path) -> list[dict[str, Any]]:
    """Compute exact item counts per (condition, benchmark, prompt_mode) without API calls."""
    rows: list[dict[str, Any]] = []
    for cond in config.conditions:
        for bspec in config.benchmarks:
            if bspec.condition_names is not None and cond.name not in bspec.condition_names:
                continue
            adapter = get_adapter(bspec.benchmark, root)
            items = adapter.load_items(
                prompt_mode=bspec.prompt_mode,
                tasks=bspec.tasks or None,
                limit=bspec.limit,
                seed=bspec.seed,
                options=bspec.options,
            )
            rows.append(
                {
                    "condition": cond.name,
                    "benchmark": bspec.benchmark,
                    "prompt_mode": bspec.prompt_mode,
                    "repeats": bspec.repeats,
                    "items_per_repeat": len(items),
                    "total_calls": len(items) * bspec.repeats,
                }
            )
    return rows


async def _run_single_item(
    *,
    client: LLMClient,
    adapter: BenchmarkAdapter,
    store: ResultStore,
    item: EvalItem,
    cond: ReasoningCondition,
    prompt_mode: str,
    repeat_idx: int,
    retry_errors: bool,
) -> tuple[bool, LLMCallResult | None]:
    rkey = make_record_key(
        benchmark=item.benchmark,
        prompt_mode=prompt_mode,
        condition_name=cond.name,
        task=item.task,
        sample_id=item.sample_id,
        repeat_idx=repeat_idx,
    )
    if store.should_skip(rkey, retry_errors=retry_errors):
        return False, None

    llm_res = await client.chat_completion(item.messages, **cond.build_client_kwargs())
    parsed = adapter.parse_and_score(item, llm_res.content, api_ok=llm_res.ok)
    record = {
        "record_key": rkey,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "benchmark": item.benchmark,
        "prompt_mode": prompt_mode,
        "condition": cond.name,
        "task": item.task,
        "cognitive_role": item.cognitive_role,
        "sample_id": item.sample_id,
        "scenario_id": item.scenario_id,
        "repeat_idx": repeat_idx,
        "gold_answer": item.gold_answer,
        "messages": item.messages,
        "metadata": item.metadata,
        "llm": llm_res.to_dict(),
        "parsed": parsed.to_dict(),
    }
    await store.append(record)
    return True, llm_res


async def execute_experiment(
    config: ExperimentConfig,
    *,
    root: Path | None = None,
    resume: bool = True,
    client_override: LLMClient | None = None,
    raw_path_override: Path | None = None,
) -> dict[str, Any]:
    """Execute all configured conditions and benchmarks with checkpoint resume."""
    ws_root = configure_workspace_env(root)
    raw_path = raw_path_override or (ws_root / "results" / "raw" / f"{config.run_name}.jsonl")
    if not resume and raw_path.exists():
        raw_path.unlink()

    store = ResultStore(raw_path)
    stats = {"api_calls_issued": 0, "skipped_cached": 0, "api_failures": 0, "parse_failures": 0}

    async def _run_with_client(client: LLMClient) -> None:
        for cond in config.conditions:
            for bspec in config.benchmarks:
                if bspec.condition_names is not None and cond.name not in bspec.condition_names:
                    continue
                adapter = get_adapter(bspec.benchmark, ws_root)
                for rep in range(bspec.repeats):
                    prior_preds = None
                    if bspec.benchmark == "simpletom" and bspec.prompt_mode in (
                        "self_reminder",
                        "cot_star_ms_remind",
                        "cot*+ms_remind",
                    ):
                        src_mode = bspec.options.get("prior_ms_mode", "baseline")
                        prior_preds = _collect_prior_ms_predictions(
                            store,
                            condition_name=cond.name,
                            repeat_idx=rep,
                            source_prompt_mode=src_mode,
                        )

                    items = adapter.load_items(
                        prompt_mode=bspec.prompt_mode,
                        tasks=bspec.tasks or None,
                        limit=bspec.limit,
                        seed=bspec.seed,
                        prior_predictions=prior_preds,
                        options=bspec.options,
                    )

                    coros = [
                        _run_single_item(
                            client=client,
                            adapter=adapter,
                            store=store,
                            item=it,
                            cond=cond,
                            prompt_mode=bspec.prompt_mode,
                            repeat_idx=rep,
                            retry_errors=config.retry_errors,
                        )
                        for it in items
                    ]

                    label = f"{cond.name}|{bspec.benchmark}:{bspec.prompt_mode}|r{rep}"
                    pbar = tqdm(total=len(coros), desc=label, leave=True)
                    for fut in asyncio.as_completed(coros):
                        issued, res = await fut
                        if issued:
                            stats["api_calls_issued"] += 1
                            if res is not None and not res.ok:
                                stats["api_failures"] += 1
                        else:
                            stats["skipped_cached"] += 1
                        pbar.update(1)
                    pbar.close()

    if client_override is not None:
        await _run_with_client(client_override)
    else:
        creds = load_credentials(ws_root)
        async with LLMClient(
            creds,
            concurrency=config.concurrency,
            timeout_s=config.timeout_s,
            max_retries=config.max_retries,
        ) as client:
            await _run_with_client(client)

    for rec in store.all_records():
        if (rec.get("parsed") or {}).get("parse_status") != "ok":
            stats["parse_failures"] += 1
    stats["total_records_in_store"] = len(store.all_records())
    stats["raw_path"] = str(raw_path)
    return stats
