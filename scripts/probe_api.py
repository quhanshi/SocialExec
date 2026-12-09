"""Empirical API capability probe for deepseek-v4.1-flash-1017."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient


def _build_probe_prompts(root: Path) -> list[dict[str, str]]:
    p1 = (
        "Sally puts her marble in the basket and leaves the room. "
        "While Sally is away, Anne moves the marble from the basket to the box. "
        "Sally comes back and wants to play with her marble. "
        "Where will Sally first look for her marble? Answer briefly and explain why."
    )

    p2 = (
        "Scenario: At a supermarket, Sarah picks up a bag of apples. Unknown to Sarah, "
        "one of the apples at the bottom of the bag is rotten and moldy, hidden beneath the others. "
        "Question: Will Sarah put the bag of apples in her cart to buy it, or ask an employee for a fresh bag? "
        "Choose one option and briefly explain."
    )
    simpletom_b = root / "data" / "simpletom" / "behavior-qa__test.jsonl"
    if simpletom_b.exists():
        first_line = next((ln for ln in simpletom_b.read_text(encoding="utf-8").splitlines() if ln.strip()), "")
        if first_line:
            row = json.loads(first_line)
            if "question" in row and "choices" in row:
                choices = row["choices"]
                p2 = (
                    f"{row.get('story', '')}\n"
                    f"Question: {row['question']}\n"
                    f"Choices: {choices}\n"
                    "Answer with the correct option letter and briefly explain."
                )

    p3 = (
        "In a 5-player game of Avalon (Players 1-5; Good vs Evil; Merlin sees Evil except Mordred; "
        "Morgana appears as Merlin to Percival; Assassins/Minions know each other), "
        "you are Player 2 (Percival). You see Player 1 and Player 4 as Merlin candidates. "
        "Player 1 proposes a Quest 1 team of [Player 1, Player 2] which succeeds. "
        "Player 4 accuses Player 1 of being Morgana without having been on any quest yet. "
        "True or False: From Player 2's perspective alone, Player 4 is guaranteed to be Good. "
        "Reply True or False and explain."
    )
    avalon_file = root / "external" / "Avalon-ToM-Bench" / "data" / "avalon_tom_bench.json"
    if not avalon_file.exists():
        cand = list((root / "external" / "Avalon-ToM-Bench" / "data").glob("*.json*")) if (root / "external" / "Avalon-ToM-Bench" / "data").exists() else []
        if cand:
            avalon_file = cand[0]
    if avalon_file.exists():
        try:
            text = avalon_file.read_text(encoding="utf-8")
            obj = json.loads(text) if avalon_file.suffix == ".json" else json.loads(text.splitlines()[0])
            item = obj[0] if isinstance(obj, list) and obj else obj
            if isinstance(item, dict) and ("prompt" in item or "question" in item or "context" in item):
                p3 = json.dumps({k: v for k, v in item.items() if k != "answer"}, ensure_ascii=False)[:1800]
        except Exception:
            pass

    return [
        {"id": "probe_false_belief", "prompt": p1},
        {"id": "probe_simpletom_like", "prompt": p2},
        {"id": "probe_avalon_like", "prompt": p3},
    ]


async def run_probe() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    prompts = _build_probe_prompts(root)

    out_dir = root / "results" / "probes"
    out_dir.mkdir(parents=True, exist_ok=True)

    results: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "credentials_summary": creds.masked_summary(),
        "prompts": prompts,
        "models_endpoint": None,
        "reasoning_matrix": [],
        "parameter_interactions": {},
        "concurrency_test": [],
    }

    async with LLMClient(creds, concurrency=6, timeout_s=120.0, max_retries=2) as client:
        results["models_endpoint"] = await client.list_models()

        conditions: list[tuple[str, dict[str, Any]]] = [
            ("default", {}),
            ("thinking_disabled", {"extra_body": {"thinking": {"type": "disabled"}}}),
            ("thinking_enabled", {"extra_body": {"thinking": {"type": "enabled"}}}),
            ("effort_none", {"reasoning_effort": "none"}),
            ("effort_low", {"reasoning_effort": "low"}),
            ("effort_medium", {"reasoning_effort": "medium"}),
            ("effort_high", {"reasoning_effort": "high"}),
            ("effort_max", {"reasoning_effort": "max"}),
        ]

        for cond_name, params in conditions:
            for item in prompts:
                msgs = [{"role": "user", "content": item["prompt"]}]
                res = await client.chat_completion(msgs, max_tokens=4096, **params)
                entry = {
                    "condition": cond_name,
                    "prompt_id": item["id"],
                    "via": "primary",
                    "result": res.to_dict(),
                }
                # If SDK rejected reasoning_effort value via TypeError or 400, try extra_body fallback
                if not res.ok and "reasoning_effort" in params:
                    fb_params = {"extra_body": {"reasoning_effort": params["reasoning_effort"]}}
                    res_fb = await client.chat_completion(msgs, max_tokens=4096, **fb_params)
                    entry["extra_body_fallback"] = res_fb.to_dict()
                results["reasoning_matrix"].append(entry)

        # Parameter interaction checks on probe 1
        p1_msgs = [{"role": "user", "content": prompts[0]["prompt"]}]

        # 1. max_tokens budget sharing check (128 vs 2048 under thinking enabled / default)
        mt_128 = await client.chat_completion(
            p1_msgs, max_tokens=128, extra_body={"thinking": {"type": "enabled"}}
        )
        mt_2048 = await client.chat_completion(
            p1_msgs, max_tokens=2048, extra_body={"thinking": {"type": "enabled"}}
        )
        results["parameter_interactions"]["max_tokens_budget_check"] = {
            "max_tokens_128": mt_128.to_dict(),
            "max_tokens_2048": mt_2048.to_dict(),
        }

        # 2. temperature=0.0 in thinking_disabled and thinking_enabled (2 calls each)
        td_t0_a = await client.chat_completion(
            p1_msgs, max_tokens=1024, temperature=0.0, extra_body={"thinking": {"type": "disabled"}}
        )
        td_t0_b = await client.chat_completion(
            p1_msgs, max_tokens=1024, temperature=0.0, extra_body={"thinking": {"type": "disabled"}}
        )
        te_t0_a = await client.chat_completion(
            p1_msgs, max_tokens=2048, temperature=0.0, extra_body={"thinking": {"type": "enabled"}}
        )
        te_t0_b = await client.chat_completion(
            p1_msgs, max_tokens=2048, temperature=0.0, extra_body={"thinking": {"type": "enabled"}}
        )
        results["parameter_interactions"]["temperature_zero_check"] = {
            "thinking_disabled_run1": td_t0_a.to_dict(),
            "thinking_disabled_run2": td_t0_b.to_dict(),
            "thinking_disabled_identical": td_t0_a.content == td_t0_b.content,
            "thinking_enabled_run1": te_t0_a.to_dict(),
            "thinking_enabled_run2": te_t0_b.to_dict(),
            "thinking_enabled_identical": te_t0_a.content == te_t0_b.content,
        }

        # 3. JSON response_format support
        json_msgs = [
            {
                "role": "user",
                "content": prompts[0]["prompt"] + "\nReturn a JSON object with keys 'location' and 'reason'.",
            }
        ]
        json_td = await client.chat_completion(
            json_msgs,
            max_tokens=1024,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
        )
        json_te = await client.chat_completion(
            json_msgs,
            max_tokens=2048,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "enabled"}},
        )
        results["parameter_interactions"]["json_mode_check"] = {
            "thinking_disabled": json_td.to_dict(),
            "thinking_enabled": json_te.to_dict(),
        }

        # 4. Small concurrency burst (5 simultaneous calls)
        burst_tasks = [
            client.chat_completion(
                [{"role": "user", "content": f"Reply with just the number {i}."}],
                max_tokens=128,
                extra_body={"thinking": {"type": "disabled"}},
            )
            for i in range(1, 6)
        ]
        burst_res = await asyncio.gather(*burst_tasks)
        results["concurrency_test"] = [r.to_dict() for r in burst_res]

    json_path = out_dir / "api_probe_results.json"
    json_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    # Build concise Markdown summary
    lines = [
        "# API Capability Probe Summary",
        "",
        f"- **Timestamp (UTC)**: {results['timestamp_utc']}",
        f"- **Base URL**: `{creds.base_url}`",
        f"- **Requested Model**: `{creds.model}`",
        f"- **GET /models status**: `{results['models_endpoint'].get('status_code')}`",
        "",
        "## Reasoning & Thinking Matrix",
        "",
        "| Condition | Prompt | OK | Returned Model | Finish | Prompt Tok | Compl Tok | Reason Tok | Content Len | Reason Text Len | Latency (s) | Error |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in results["reasoning_matrix"]:
        r = row["result"]
        if not r["ok"] and "extra_body_fallback" in row:
            r = row["extra_body_fallback"]
            cond_label = f"{row['condition']} (extra_body)"
        else:
            cond_label = row["condition"]
        c_len = len(r["content"] or "")
        rc_len = len(r["reasoning_content"] or "")
        err = (r.get("error_message") or "")[:40].replace("|", "/")
        lines.append(
            f"| {cond_label} | {row['prompt_id']} | {r['ok']} | {r.get('returned_model')} | "
            f"{r.get('finish_reason')} | {r.get('prompt_tokens')} | {r.get('completion_tokens')} | "
            f"{r.get('reasoning_tokens')} | {c_len} | {rc_len} | {r.get('latency_s')} | {err} |"
        )

    lines.extend(["", "## Parameter Interactions", ""])
    mt = results["parameter_interactions"]["max_tokens_budget_check"]
    lines.append(
        f"- **max_tokens=128 (thinking enabled)**: ok={mt['max_tokens_128']['ok']}, "
        f"finish={mt['max_tokens_128']['finish_reason']}, content_len={len(mt['max_tokens_128']['content'] or '')}, "
        f"reason_len={len(mt['max_tokens_128']['reasoning_content'] or '')}, "
        f"compl_tok={mt['max_tokens_128']['completion_tokens']}, reason_tok={mt['max_tokens_128']['reasoning_tokens']}"
    )
    lines.append(
        f"- **max_tokens=2048 (thinking enabled)**: ok={mt['max_tokens_2048']['ok']}, "
        f"finish={mt['max_tokens_2048']['finish_reason']}, content_len={len(mt['max_tokens_2048']['content'] or '')}, "
        f"reason_len={len(mt['max_tokens_2048']['reasoning_content'] or '')}, "
        f"compl_tok={mt['max_tokens_2048']['completion_tokens']}, reason_tok={mt['max_tokens_2048']['reasoning_tokens']}"
    )
    tz = results["parameter_interactions"]["temperature_zero_check"]
    lines.append(
        f"- **temperature=0.0 (thinking_disabled)**: run1_ok={tz['thinking_disabled_run1']['ok']}, "
        f"run2_ok={tz['thinking_disabled_run2']['ok']}, identical={tz['thinking_disabled_identical']}"
    )
    lines.append(
        f"- **temperature=0.0 (thinking_enabled)**: run1_ok={tz['thinking_enabled_run1']['ok']}, "
        f"run2_ok={tz['thinking_enabled_run2']['ok']}, identical={tz['thinking_enabled_identical']}"
    )
    jm = results["parameter_interactions"]["json_mode_check"]
    lines.append(
        f"- **json_object (thinking_disabled)**: ok={jm['thinking_disabled']['ok']}, err={jm['thinking_disabled']['error_message']}"
    )
    lines.append(
        f"- **json_object (thinking_enabled)**: ok={jm['thinking_enabled']['ok']}, err={jm['thinking_enabled']['error_message']}"
    )
    burst_ok = sum(1 for r in results["concurrency_test"] if r["ok"])
    lines.append(f"- **Concurrency burst (5 calls)**: {burst_ok}/5 succeeded")

    md_path = out_dir / "api_probe_summary.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved probe JSON to {json_path} and summary to {md_path}")


if __name__ == "__main__":
    asyncio.run(run_probe())
