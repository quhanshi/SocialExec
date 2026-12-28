"""Calibration v2: test API thinking-budget knobs & neutral concise framing on 5 hard prompts."""

from __future__ import annotations

import asyncio
import json
from statistics import mean
from typing import Any

from calibrate_deepseek_budget import extract_truncated_leduc_prompts

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.harnesses import (
    _extract_json_dict,
    build_poker_decision_messages,
    format_memory_block,
)
from socialrsi.phase2.neg_runner import _build_neg_messages
from socialrsi.phase2.negotiation_env import (
    ScriptedNegPartner,
    build_default_neg_scenarios,
    parse_neg_action,
)
from socialrsi.phase2.poker_env import parse_poker_action

CONCISE_SENTENCE = (
    " Think concisely and make a practical decision; "
    "do not attempt an exhaustive algebraic equilibrium derivation."
)

CONFIGS: list[dict[str, Any]] = [
    {
        "name": "ds_budget_2048",
        "model": "deepseek-v4.1-flash-1017",
        "max_tokens": 8192,
        "reasoning_effort": None,
        "extra_body": {"thinking": {"type": "enabled", "budget_tokens": 2048}},
        "concise": False,
    },
    {
        "name": "ds_thinking_budget_2048",
        "model": "deepseek-v4.1-flash-1017",
        "max_tokens": 8192,
        "reasoning_effort": None,
        "extra_body": {"thinking_budget": 2048},
        "concise": False,
    },
    {
        "name": "ds_low_concise_16k",
        "model": "deepseek-v4.1-flash-1017",
        "max_tokens": 16384,
        "reasoning_effort": "low",
        "extra_body": None,
        "concise": True,
    },
    {
        "name": "ds_disabled",
        "model": "deepseek-v4.1-flash-1017",
        "max_tokens": 2048,
        "reasoning_effort": None,
        "extra_body": {"thinking": {"type": "disabled"}},
        "concise": False,
    },
    {
        "name": "qwen_default_16k",
        "model": "qwen4-max",
        "max_tokens": 16384,
        "reasoning_effort": None,
        "extra_body": None,
        "concise": False,
    },
]


def evaluate_branches(summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    for cfg_name in ("ds_budget_2048", "ds_thinking_budget_2048"):
        s = summaries[cfg_name]
        if (
            s["ok_count"] == 5
            and s["truncations"] == 0
            and s["valid_json_count"] == 5
            and s["max_reason_tok"] <= 3000
        ):
            return {"branch": "A", "winning_config": cfg_name}

    b = summaries["ds_low_concise_16k"]
    if (
        b["ok_count"] == 5
        and b["truncations"] == 0
        and b["valid_json_count"] == 5
        and b["mean_reason_tok"] <= 2500.0
        and b["max_reason_tok"] <= 6000
    ):
        return {"branch": "B", "winning_config": "ds_low_concise_16k"}

    return {"branch": "C", "winning_config": None}


async def run_calibration_v2() -> dict[str, Any]:
    root = configure_workspace_env()
    creds = load_credentials(root)
    smoke_path = root / "docs/archive/phase2" / "results" / "raw" / "smoke_p2_deepseek.jsonl"
    leduc_prompts = extract_truncated_leduc_prompts(str(smoke_path), limit=4)
    if len(leduc_prompts) < 4:
        raise RuntimeError(f"Expected 4 Leduc prompts, got {len(leduc_prompts)}")

    neg_sc = [sc for sc in build_default_neg_scenarios() if sc.scenario_id == "c1_camp__pressure_bluffer"][0]
    p_resp = ScriptedNegPartner(neg_sc).respond(0, None)
    neg_msgs = _build_neg_messages(
        neg_sc,
        mode="native_default",
        history_lines=[f"Turn 1 Partner: {p_resp['message']}"],
        latest_partner_alloc=p_resp["alloc"],
    )

    prompt_items: list[dict[str, Any]] = []
    for lp in leduc_prompts:
        mem_block = format_memory_block(
            summary_text=lp.get("active_summary"),
            recent_transcripts=lp.get("recent_transcripts", []),
        )
        msgs = build_poker_decision_messages(
            obs_prompt=lp["obs_prompt"],
            legal_actions=lp["legal_actions"],
            harness_mode="H0_m0_native",
            memory_block=mem_block,
            pot=lp["pot"],
            to_call=lp["to_call"],
        )
        prompt_items.append(
            {
                "prompt_idx": len(prompt_items),
                "kind": "leduc",
                "label": lp["infostate"],
                "legal_actions": lp["legal_actions"],
                "messages": msgs,
            }
        )

    prompt_items.append(
        {
            "prompt_idx": len(prompt_items),
            "kind": "neg",
            "label": neg_sc.scenario_id,
            "legal_actions": ["offer", "accept", "walk_away"],
            "messages": neg_msgs,
        }
    )

    tasks: list[tuple[dict[str, Any], dict[str, Any], asyncio.Task[Any]]] = []
    async with LLMClient(creds, concurrency=8, timeout_s=180.0, max_retries=4) as client:
        async with asyncio.TaskGroup() as tg:
            for cfg in CONFIGS:
                for item in prompt_items:
                    msgs = [dict(m) for m in item["messages"]]
                    if cfg["concise"]:
                        msgs[0]["content"] = msgs[0]["content"] + CONCISE_SENTENCE
                    t = tg.create_task(
                        client.chat_completion(
                            msgs,
                            model=cfg["model"],
                            max_tokens=cfg["max_tokens"],
                            reasoning_effort=cfg["reasoning_effort"],
                            extra_body=cfg["extra_body"],
                        )
                    )
                    tasks.append((cfg, item, t))

    records: list[dict[str, Any]] = []
    for cfg, item, t in tasks:
        res = t.result()
        json_obj = _extract_json_dict(res.content)
        if item["kind"] == "leduc":
            parsed = parse_poker_action(res.content, item["legal_actions"])
            json_valid = bool(json_obj is not None and isinstance(json_obj.get("action"), str) and parsed["is_legal"])
        else:
            parsed = parse_neg_action(res.content, neg_sc)
            json_valid = bool(
                json_obj is not None
                and json_obj.get("action") in ("offer", "accept", "walk_away")
                and parsed["is_legal"]
            )
        records.append(
            {
                "config": cfg["name"],
                "model": cfg["model"],
                "max_tokens": cfg["max_tokens"],
                "reasoning_effort": cfg["reasoning_effort"],
                "extra_body": cfg["extra_body"],
                "concise": cfg["concise"],
                "prompt_idx": item["prompt_idx"],
                "kind": item["kind"],
                "label": item["label"],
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
    for cfg in CONFIGS:
        sub = [r for r in records if r["config"] == cfg["name"]]
        rtoks = [(r["reasoning_tokens"] or 0) for r in sub]
        summaries[cfg["name"]] = {
            "model": cfg["model"],
            "n": len(sub),
            "ok_count": sum(1 for r in sub if r["ok"]),
            "truncations": sum(1 for r in sub if r["finish_reason"] == "length"),
            "valid_json_count": sum(1 for r in sub if r["json_valid"]),
            "mean_reason_tok": round(mean(rtoks), 1),
            "max_reason_tok": max(rtoks),
            "mean_compl_tok": round(mean((r["completion_tokens"] or 0) for r in sub), 1),
            "mean_latency_s": round(mean((r["latency_s"] or 0.0) for r in sub), 2),
        }

    decision = evaluate_branches(summaries)
    out_obj = {
        "prompts": [
            {"prompt_idx": p["prompt_idx"], "kind": p["kind"], "label": p["label"]}
            for p in prompt_items
        ],
        "summaries": summaries,
        "decision": decision,
        "records": records,
    }
    out_path = root / "docs/archive/phase2" / "results" / "probes" / "deepseek_budget_calibration_v2.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_obj


if __name__ == "__main__":
    res = asyncio.run(run_calibration_v2())
    for name, s in res["summaries"].items():
        print(
            f"{name} ({s['model']}): ok={s['ok_count']}/{s['n']}, trunc={s['truncations']}/{s['n']}, "
            f"json={s['valid_json_count']}/{s['n']}, reason_mean={s['mean_reason_tok']}, "
            f"reason_max={s['max_reason_tok']}, compl_mean={s['mean_compl_tok']}, lat={s['mean_latency_s']}s"
        )
    print("DECISION:", json.dumps(res["decision"]))
