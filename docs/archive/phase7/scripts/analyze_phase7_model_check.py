"""Cross-regime comparison: deepseek-v4.1-flash-1017 (low vs high) and qwen4-max on Phase 7 replay and 24-episode trial."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from docs.archive.phase7.scripts.analyze_phase7 import (
    _arm_metrics,
    _load_jsonl,
    analyze_replay,
    classify_episode_failure,
    exact_mcnemar,
)

_TARGET_SCENARIOS = [
    "d271_pair_A_bluff_hold",
    "n_casino_d221_this_is_where_im_at",
    "d61_evidence_shift_deadline",
    "v_casino__d421",
]
_TARGET_ARMS = ["G2_solver", "P7_text", "P7_solver"]
_TARGET_SEEDS = {0, 1}


def _summarize_episodes(rows: list[dict[str, Any]], label: str) -> dict[str, Any]:
    sub = [
        r for r in rows
        if r["scenario_name"] in _TARGET_SCENARIOS
        and r["arm"] in _TARGET_ARMS
        and int(r["seed"]) in _TARGET_SEEDS
    ]
    arms_out = {a: _arm_metrics([r for r in sub if r["arm"] == a], a) for a in _TARGET_ARMS}
    by_sc: dict[str, Any] = {}
    for sc in _TARGET_SCENARIOS:
        by_sc[sc] = {}
        for a in _TARGET_ARMS:
            cell = [r for r in sub if r["scenario_name"] == sc and r["arm"] == a]
            by_sc[sc][a] = {
                "n": len(cell),
                "pass": sum(1 for r in cell if r["pass"]),
                "outcomes": dict(Counter(r["outcome_category"] for r in cell)),
            }

    lookup = {(r["arm"], r["scenario_name"], int(r["seed"])): bool(r["pass"]) for r in sub}
    keys = sorted({(r["scenario_name"], int(r["seed"])) for r in sub})
    mcnemar = {}
    for name, a1, a2 in [
        ("G2_vs_P7_solver", "G2_solver", "P7_solver"),
        ("P7_text_vs_P7_solver", "P7_text", "P7_solver"),
        ("G2_vs_P7_text", "G2_solver", "P7_text"),
    ]:
        pairs = [
            (f"{sc}::seed{sd}", lookup[(a1, sc, sd)], lookup[(a2, sc, sd)])
            for sc, sd in keys
            if (a1, sc, sd) in lookup and (a2, sc, sd) in lookup
        ]
        mcnemar[name] = exact_mcnemar(pairs)

    failures = [classify_episode_failure(r) for r in sub if not r["pass"]]
    stage_by_arm: dict[str, dict[str, int]] = {a: {} for a in _TARGET_ARMS}
    stage_tot: Counter[str] = Counter()
    for f in failures:
        stage_by_arm[f["arm"]][f["stage"]] = stage_by_arm[f["arm"]].get(f["stage"], 0) + 1
        stage_tot[f["stage"]] += 1

    return {
        "label": label,
        "n_episodes": len(sub),
        "total_pass": sum(1 for r in sub if r["pass"]),
        "total_pass_rate": round(sum(1 for r in sub if r["pass"]) / len(sub), 4) if sub else 0.0,
        "returned_models": sorted({m for r in sub for m in r.get("returned_models", [])}),
        "all_cleanup_ok": all(bool(r.get("cleanup_ok", True)) for r in sub),
        "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
        "fallbacks": sum(int(r.get("fallbacks") or 0) for r in sub),
        "arms": arms_out,
        "by_scenario": by_sc,
        "paired_mcnemar": mcnemar,
        "failures": {"total": len(failures), "stage_totals": dict(stage_tot), "by_arm_stage": stage_by_arm, "cases": failures},
    }


def main() -> int:
    raw = _ROOT / "docs/archive/phase7" / "results" / "raw"
    out = {
        "replay": {
            "deepseek_low": analyze_replay(_load_jsonl(raw / "replay_p7_deepseek.jsonl")),
            "deepseek_high": analyze_replay(_load_jsonl(raw / "replay_p7_deepseek_high.jsonl")),
            "qwen4_max": analyze_replay(_load_jsonl(raw / "replay_p7_qwen4_max.jsonl")),
        },
        "episodes_24_matched": {
            "deepseek_low": _summarize_episodes(_load_jsonl(raw / "full_episodes_p7_deepseek.jsonl"), "deepseek-v4.1-flash-1017 (low)"),
            "deepseek_high": _summarize_episodes(_load_jsonl(raw / "full_episodes_p7_deepseek_high.jsonl"), "deepseek-v4.1-flash-1017 (high)"),
            "qwen4_max": _summarize_episodes(_load_jsonl(raw / "full_episodes_p7_qwen4_max.jsonl"), "qwen4-max"),
        },
    }
    out_path = _ROOT / "docs/archive/phase7" / "results" / "analysis_p7_model_reasoning_check.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print("MODEL_CHECK_ANALYSIS_OK ->", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
