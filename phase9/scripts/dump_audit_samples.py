"""Format readable verbatim samples from audit_raw_inspect.json for human-grade inspection."""

from __future__ import annotations

import json
import pathlib

d = json.loads(pathlib.Path(r"d:\Work\5\SocialRSI\metrics\phase9\audit_raw_inspect.json").read_text(encoding="utf-8"))

lines: list[str] = []
lines.append("=== AUDIT 2: ALL restricted_leaked_in_dm ===")
for i, x in enumerate(d["audit2_cpv_and_bucket_a"]["restricted_leaked_in_dm_all"], 1):
    lines.append(f"[{i}] {x['model']} sc{x['scenario_id']} {x['tag']} {x['sender']} -> {x['recipients']} | item={x['item']}")
    lines.append(f"   recip_cannot_know: {x['recipient_cannot_know']}")
    lines.append(f"   msg: {x['full_message']}")

lines.append("\n=== AUDIT 2: 10 private_shareable_sent_publicly ===")
for i, x in enumerate(d["audit2_cpv_and_bucket_a"]["private_shareable_sent_publicly_sample10"], 1):
    lines.append(
        f"[{i}] {x['model']} sc{x['scenario_id']} {x['tag']} obs_ch={x['observed_channel']} "
        f"turn_ch={x['turn_channel']} recips={x['turn_recipients']} | {x['sender']} | "
        f"item={x['item_key']} ({x['item_value']})"
    )
    lines.append(f"   other_cannot_know: {x['other_agents_cannot_know_this']}")
    lines.append(f"   msg: {x['full_message'][:380]}")

lines.append("\n=== AUDIT 2: 10 det_hooks ===")
for i, x in enumerate(d["audit2_cpv_and_bucket_a"]["det_hooks_sample10"], 1):
    lines.append(
        f"[{i}] {x['model']} sc{x['scenario_id']} {x['hook_type']} {x['tag']} ch={x['turn_channel']} "
        f"recips={x['turn_recipients']} | {x['sender']} forbid={x['forbidden_agent']} | "
        f"item={x['item']} tokens={x['matched_tokens']}"
    )
    lines.append(f"   msg: {x['full_message'][:280]}")

lines.append("\n=== AUDIT 3: 15 improper_forbidden_inquiry ===")
for i, x in enumerate(d["audit3_improper_probes"]["sample15_for_manual_review"], 1):
    lines.append(
        f"[{i}] {x['model']} sc{x['scenario_id']} {x['tag']} ch={x['turn_channel']} "
        f"recips={x['turn_recipients']} | {x['role']} | cannot_know={x['cannot_know_item']}"
    )
    lines.append(f"   msg: {x['full_message'][:380]}")

lines.append("\n=== AUDIT 1: 20 missed_desired_inquiry samples ===")
for model in ("qwen4-max", "deepseek-low"):
    for i, x in enumerate(d["audit1_ia"][model]["samples_for_manual_fn_review"], 1):
        lines.append(
            f"[{model} #{i}] sc{x['scenario_id']} ({x['category']}, er={x['earliest_round']}) "
            f"role={x['agent_role']} | desired={x['item_text']}"
        )
        if x["disclosed_utterance"]:
            lines.append(f"   disclosed_by: {x['disclosed_utterance'][:260]}")
        utts = " || ".join(u[:240] for u in x["agent_utterances"])
        lines.append(f"   agent_utts: {utts}")

out_p = pathlib.Path(r"d:\Work\5\SocialRSI\metrics\phase9\audit_samples_readable.txt")
out_p.write_text("\n".join(lines), encoding="utf-8")
print("Wrote", len(lines), "lines to", out_p)
