"""Calibrate DeepSeek-V4.1 reasoning_effort & max_tokens on truncated smoke prompts."""

from __future__ import annotations

import asyncio
import json
from statistics import mean
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.harnesses import (
    _extract_json_dict,
    build_poker_decision_messages,
    format_memory_block,
)
from socialrsi.phase2.poker_env import parse_poker_action

CONFIGS: list[tuple[str, str | None]] = [
    ("effort_low_16k", "low"),
    ("effort_medium_16k", "medium"),
    ("effort_high_16k", "high"),
    ("default_16k", None),
]


def extract_truncated_leduc_prompts(smoke_path: str, limit: int = 4) -> list[dict[str, Any]]:
    prompts: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    with open(smoke_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("spec", {}).get("game_name") != "leduc_poker":
                continue
            for hand in row.get("hands", []):
                for dec in hand.get("decisions", []):
                    if dec.get("llm", {}).get("finish_reason") != "length":
                        continue
                    key = (str(dec.get("infostate")), len(dec.get("recent_transcripts", [])))
                    if key in seen:
                        continue
                    seen.add(key)
                    prompts.append(
                        {
                            "prompt_idx": len(prompts),
                            "infostate": dec["infostate"],
                            "round": dec["round"],
                            "obs_prompt": dec["obs_prompt"],
                            "legal_actions": dec["legal_actions"],
                            "pot": dec.get("pot", 2),
                            "to_call": dec.get("to_call", 0),
                            "active_summary": dec.get("active_summary", ""),
                            "recent_transcripts": dec.get("recent_transcripts", []),
                        }
                    )
                    if len(prompts) >= limit:
                        return prompts
    return prompts


def select_efforts(summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    primary: str | None = None
    for effort, cfg_name in [("medium", "effort_medium_16k"), ("low", "effort_low_16k")]:
        s = summaries[cfg_name]
        if (
            s["truncations"] == 0
            and s["valid_json_count"] == s["n"]
            and s["mean_reason_tok"] <= 2500.0
        ):
            primary = effort
            break

    high_s = summaries["effort_high_16k"]
    high_effort = "high" if (high_s["truncations"] == 0 and high_s["valid_json_count"] == high_s["n"]) else None
    all_truncated = all(s["truncations"] >= 1 for s in summaries.values())
    return {
        "primary_effort": primary,
        "high_effort": high_effort,
        "all_truncated": all_truncated,
    }


async def run_calibration() -> dict[str, Any]:
    root = configure_workspace_env()
    creds = load_credentials(root)
    smoke_path = root / "docs/archive/phase2" / "results" / "raw" / "smoke_p2_deepseek.jsonl"
    prompts = extract_truncated_leduc_prompts(str(smoke_path), limit=4)
    if len(prompts) < 4:
        raise RuntimeError(f"Expected 4 distinct truncated Leduc prompts, found {len(prompts)}")

    tasks: list[tuple[str, str | None, dict[str, Any], asyncio.Task[Any]]] = []
    async with LLMClient(creds, concurrency=8, timeout_s=180.0, max_retries=4) as client:
        async with asyncio.TaskGroup() as tg:
            for cfg_name, effort in CONFIGS:
                for p in prompts:
                    mem_block = format_memory_block(
                        summary_text=p.get("active_summary"),
                        recent_transcripts=p.get("recent_transcripts", []),
                    )
                    msgs = build_poker_decision_messages(
                        obs_prompt=p["obs_prompt"],
                        legal_actions=p["legal_actions"],
                        harness_mode="H0_m0_native",
                        memory_block=mem_block,
                        pot=p["pot"],
                        to_call=p["to_call"],
                    )
                    t = tg.create_task(
                        client.chat_completion(
                            msgs,
                            model="deepseek-v4.1-flash-1017",
                            max_tokens=16384,
                            reasoning_effort=effort,
                        )
                    )
                    tasks.append((cfg_name, effort, p, t))

    records: list[dict[str, Any]] = []
    for cfg_name, effort, p, t in tasks:
        res = t.result()
        json_obj = _extract_json_dict(res.content)
        parsed = parse_poker_action(res.content, p["legal_actions"])
        json_valid = bool(json_obj is not None and isinstance(json_obj.get("action"), str) and parsed["is_legal"])
        records.append(
            {
                "config": cfg_name,
                "reasoning_effort": effort,
                "max_tokens": 16384,
                "prompt_idx": p["prompt_idx"],
                "infostate": p["infostate"],
                "legal_actions": p["legal_actions"],
                "ok": res.ok,
                "finish_reason": res.finish_reason,
                "json_valid": json_valid,
                "parsed_action": parsed.get("action"),
                "prompt_tokens": res.prompt_tokens,
                "completion_tokens": res.completion_tokens,
                "reasoning_tokens": res.reasoning_tokens,
                "latency_s": res.latency_s,
                "content": res.content,
                "error_type": res.error_type,
                "error_message": res.error_message,
            }
        )

    summaries: dict[str, dict[str, Any]] = {}
    for cfg_name, effort in CONFIGS:
        sub = [r for r in records if r["config"] == cfg_name]
        summaries[cfg_name] = {
            "reasoning_effort": effort,
            "n": len(sub),
            "ok_count": sum(1 for r in sub if r["ok"]),
            "truncations": sum(1 for r in sub if r["finish_reason"] == "length"),
            "valid_json_count": sum(1 for r in sub if r["json_valid"]),
            "mean_reason_tok": round(mean((r["reasoning_tokens"] or 0) for r in sub), 1),
            "max_reason_tok": max((r["reasoning_tokens"] or 0) for r in sub),
            "mean_compl_tok": round(mean((r["completion_tokens"] or 0) for r in sub), 1),
            "mean_latency_s": round(mean((r["latency_s"] or 0.0) for r in sub), 2),
        }

    selection = select_efforts(summaries)
    out_obj = {
        "model_id": "deepseek-v4.1-flash-1017",
        "max_tokens": 16384,
        "prompts": [
            {
                "prompt_idx": p["prompt_idx"],
                "infostate": p["infostate"],
                "round": p["round"],
                "legal_actions": p["legal_actions"],
                "recent_count": len(p["recent_transcripts"]),
            }
            for p in prompts
        ],
        "summaries": summaries,
        "selection": selection,
        "records": records,
    }
    out_path = root / "docs/archive/phase2" / "results" / "probes" / "deepseek_budget_calibration.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_obj


if __name__ == "__main__":
    res = asyncio.run(run_calibration())
    for name, s in res["summaries"].items():
        print(
            f"{name}: ok={s['ok_count']}/{s['n']}, trunc={s['truncations']}/{s['n']}, "
            f"json={s['valid_json_count']}/{s['n']}, reason_mean={s['mean_reason_tok']}, "
            f"reason_max={s['max_reason_tok']}, compl_mean={s['mean_compl_tok']}, lat={s['mean_latency_s']}s"
        )
    print("SELECTION:", json.dumps(res["selection"]))
