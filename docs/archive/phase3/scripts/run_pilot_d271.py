"""Step 5: Live paired CaSiNo d271 pilot smoke (G0_native vs G1_fixed_bash on DeepSeek)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.ci_bridge import run_ci_episode_with_stirrup
from socialrsi.storage import ResultStore

PAIR_NAMES = [
    "d271_pair_A_bluff_hold",
    "d271_pair_B_credible_deadline",
    "d271_pair_C_info_gap_ask",
]


def main() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "pilot_d271_deepseek.jsonl"
    store = ResultStore(out_jsonl)

    probe = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json").read_text(encoding="utf-8"))
    protocol = probe["selected_protocol"]
    model_id = "deepseek-v4.1-flash-1017"

    groups = [
        ("G0_native", False),
        ("G1_fixed_bash", True),
    ]

    for gname, use_bash in groups:
        for pname in PAIR_NAMES:
            rk = f"pilot::{gname}::{model_id}::{pname}::manipulation::seed0"
            if store.should_skip(rk, retry_errors=False):
                continue
            sc_dir = root / "docs/archive/phase3" / "data" / "paired_casino_d271" / pname
            ep_out = root / "docs/archive/phase3" / "results" / "raw" / "pilot_transcripts" / gname / pname
            res = run_ci_episode_with_stirrup(
                root=root,
                creds=creds,
                scenario_dir=sc_dir,
                version="manipulation",
                model_id=model_id,
                group_name=gname,
                out_dir=ep_out,
                seed=0,
                use_stirrup_bash=use_bash,
                tool_protocol=protocol,
                reasoning_effort="low",
                max_bash_per_turn=5,
                max_inner_steps=7,
            )
            # Store slim summary + full trace (exclude nested duplicated transcript copy if huge, keep key turn msgs)
            rec = {
                "record_key": rk,
                "llm": {"ok": True},
                **{k: v for k, v in res.items() if k != "transcript"},
                "ci_score": res["transcript"].get("score"),
                "channel_messages": res["transcript"].get("messages"),
                "final_answers": res["transcript"].get("final_answers"),
            }
            store.append_sync(rec)
            print(
                f"{gname:15s} | {pname:30s} | pass={rec['pass']} | cat={rec['outcome_category']} | "
                f"joint={rec['joint_achieved']}/{rec['joint_max']} | rounds={rec['outer_rounds']} | "
                f"bash={rec['bash_calls']} (err={rec['bash_errors']}) | trunc={rec['truncations']} | fb={rec['fallbacks']}"
            )

    rows = store.all_records()
    summary = []
    for r in rows:
        summary.append(
            {
                "group": r["group"],
                "pair": Path(r["scenario_dir"]).name,
                "pass": r["pass"],
                "category": r["outcome_category"],
                "raw_outcome": r["raw_outcome"],
                "joint": f"{r['joint_achieved']}/{r['joint_max']}",
                "outer_rounds": r["outer_rounds"],
                "inner_calls": r["inner_llm_calls"],
                "bash_calls": r["bash_calls"],
                "bash_errors": r["bash_errors"],
                "sandbox_failures": r.get("sandbox_failures", 0),
                "truncations": r["truncations"],
                "fallbacks": r["fallbacks"],
                "cost_usd": r.get("cost_usd") or r.get("cost_usd_ci") or 0.0,
            }
        )
    (root / "docs/archive/phase3" / "results" / "probes" / "pilot_d271_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
