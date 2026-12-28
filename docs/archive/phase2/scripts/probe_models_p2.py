"""Dual-model API capability probe for deepseek-v4.1-flash-1017 and qwen4-max."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient

POKER_ACTION_PROMPT = (
    "Game: Leduc Hold'em (2 players, 1-chip ante, bet sizes 2/4, max 2 raises/round). "
    "You are Seat 0 (First to act). Round 1. Private card: J. Pot: 2. Legal actions: check, bet.\n"
    'Respond with JSON only: {"action": "<one legal action>"}'
)

BELIEF_DIST_PROMPT = (
    "Game: Leduc Hold'em (deck: two J, two Q, two K). You hold J (one J remains, two Q, two K unseen). "
    "Opponent previously bet aggressively on Round 1 against tight players. "
    "Estimate opponent private card probabilities summing to 1.0.\n"
    'Respond with JSON only: {"J": <float>, "Q": <float>, "K": <float>}'
)


def _check_json(content: str | None) -> tuple[bool, Any]:
    if not content:
        return False, None
    s = content.strip()
    if s.startswith("```"):
        lines = [ln for ln in s.splitlines() if not ln.strip().startswith("```")]
        s = "\n".join(lines).strip()
    try:
        return True, json.loads(s)
    except Exception:
        return False, None


async def probe_all(root: Path) -> dict[str, Any]:
    creds = load_credentials(root)
    prompts = [
        ("leduc_action", [{"role": "user", "content": POKER_ACTION_PROMPT}]),
        ("belief_dist", [{"role": "user", "content": BELIEF_DIST_PROMPT}]),
    ]

    ds_specs = [
        ("default", {"max_tokens": 2048}),
        ("effort_high", {"max_tokens": 4096, "reasoning_effort": "high"}),
        ("effort_max", {"max_tokens": 4096, "reasoning_effort": "max"}),
        ("thinking_disabled", {"max_tokens": 1024, "extra_body": {"thinking": {"type": "disabled"}}}),
        ("json_object_default", {"max_tokens": 2048, "response_format": {"type": "json_object"}}),
    ]

    qwen_specs = [
        ("default", {"max_tokens": 2048}),
        ("effort_low", {"max_tokens": 4096, "reasoning_effort": "low"}),
        ("effort_high", {"max_tokens": 4096, "reasoning_effort": "high"}),
        ("effort_max", {"max_tokens": 4096, "reasoning_effort": "max"}),
        ("enable_thinking_true", {"max_tokens": 4096, "extra_body": {"enable_thinking": True}}),
        ("enable_thinking_false", {"max_tokens": 1024, "extra_body": {"enable_thinking": False}}),
        ("thinking_enabled", {"max_tokens": 4096, "extra_body": {"thinking": {"type": "enabled"}}}),
        ("thinking_disabled", {"max_tokens": 1024, "extra_body": {"thinking": {"type": "disabled"}}}),
        ("json_object_default", {"max_tokens": 2048, "response_format": {"type": "json_object"}}),
    ]

    results: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "credentials_summary": creds.masked_summary(),
        "models_checked": [],
        "probes": [],
    }

    async with LLMClient(creds, concurrency=4, timeout_s=90.0, max_retries=2) as client:
        models_info = await client.list_models()
        results["models_status_code"] = models_info.get("status_code")
        payload_data = (models_info.get("payload") or {}).get("data") or []
        available_ids = {m.get("id") for m in payload_data if isinstance(m, dict)}
        results["models_checked"] = sorted(m for m in ("deepseek-v4.1-flash-1017", "qwen4-max") if m in available_ids)

        tasks = []
        meta = []
        for model_name, specs in [("deepseek-v4.1-flash-1017", ds_specs), ("qwen4-max", qwen_specs)]:
            for cond_name, params in specs:
                for p_id, msgs in prompts:
                    meta.append((model_name, cond_name, p_id, params))
                    tasks.append(client.chat_completion(msgs, model=model_name, **params))

        resps = await asyncio.gather(*tasks)
        for (model_name, cond_name, p_id, params), res in zip(meta, resps):
            json_ok, parsed_json = _check_json(res.content)
            results["probes"].append(
                {
                    "model": model_name,
                    "condition": cond_name,
                    "prompt_id": p_id,
                    "params": params,
                    "json_valid": json_ok,
                    "parsed_json": parsed_json,
                    "llm": res.to_dict(),
                }
            )
    return results


def write_summary(results: dict[str, Any], out_md: Path) -> None:
    lines = [
        "# Phase 2 Dual-Model API Probe Summary",
        "",
        f"- **Timestamp (UTC)**: {results['timestamp_utc']}",
        f"- **Base URL**: `{results['credentials_summary']['base_url']}`",
        f"- **GET /models status**: `{results.get('models_status_code')}`",
        f"- **Verified Target IDs**: `{results.get('models_checked')}`",
        "",
        "| Model | Condition | Prompt | OK | Returned Model | Finish | PromptTok | ComplTok | ReasonTok | ContentLen | ReasonLen | Latency(s) | JSONValid | Error |",
        "|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in results["probes"]:
        llm = row["llm"]
        content_len = len(llm["content"] or "")
        reason_len = len(llm["reasoning_content"] or "")
        err = (llm.get("error_message") or "")[:60].replace("|", "/")
        lines.append(
            f"| `{row['model']}` | `{row['condition']}` | `{row['prompt_id']}` | {llm['ok']} | "
            f"`{llm.get('returned_model')}` | `{llm.get('finish_reason')}` | {llm.get('prompt_tokens')} | "
            f"{llm.get('completion_tokens')} | {llm.get('reasoning_tokens')} | {content_len} | {reason_len} | "
            f"{llm.get('latency_s')} | {row['json_valid']} | {err} |"
        )
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    root = configure_workspace_env()
    out_dir = root / "docs/archive/phase2" / "results" / "probes"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = asyncio.run(probe_all(root))
    (out_dir / "api_probe_p2.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    write_summary(res, out_dir / "api_probe_p2_summary.md")
    print("WROTE_API_PROBE_P2", len(res["probes"]), "records")


if __name__ == "__main__":
    main()
