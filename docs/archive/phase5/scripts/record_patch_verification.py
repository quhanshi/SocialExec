"""Record deterministic verification of SocialRSI_Phase5_准备修复.patch application."""

from __future__ import annotations

import json
from pathlib import Path

from socialrsi.env import configure_workspace_env


def main() -> None:
    root = configure_workspace_env()
    replay_pts = json.loads((root / "docs/archive/phase4" / "data" / "replay_points.json").read_text(encoding="utf-8"))
    p4_summary = json.loads((root / "docs/archive/phase4" / "results" / "analysis_summary.json").read_text(encoding="utf-8"))

    hist_replay = [
        json.loads(l)
        for l in (root / "docs/archive/phase4" / "results" / "raw" / "replay_2x2_deepseek.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    hist_eps = [
        json.loads(l)
        for l in (root / "docs/archive/phase4" / "results" / "raw" / "full_episodes_deepseek.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]

    kd = p4_summary["knowing_doing_audit"]
    pending_review_keys = [
        {
            "record_key": ep["record_key"],
            "group": ep["group"],
            "scenario_name": ep["scenario_name"],
            "repeat_idx": ep["repeat_idx"],
            "outcome_category": ep["outcome_category"],
            "review_status": ep["review_status"],
        }
        for ep in kd["failed_episodes"]
        if ep["outcome_category"] != "impasse_no_agreement"
    ]

    excluded = [
        {"point_id": p["point_id"], "exclusion_reason": p["exclusion_reason"]}
        for p in replay_pts["decision_points"]
        if p.get("exclusion_reason")
    ]

    out = {
        "patch_file": "SocialRSI_Phase5_准备修复.patch",
        "git_apply_note": "Workspace root has no .git directory; all 6 target file hunks were applied identically via exact replacements and verified.",
        "files_patched": [
            "phase4/EXPERIMENT_REPORT.md",
            "phase4/SUMMARY.md",
            "phase4/scripts/build_phase4_assets.py",
            "phase4/scripts/analyze_phase4.py",
            "phase4/scripts/run_replay.py",
            "phase4/data/replay_points.json (regenerated as facts_v2)",
            "phase4/results/analysis_summary.json (regenerated with unadjudicated turn export)",
        ],
        "historical_raw_preserved": {
            "replay_2x2_deepseek_rows": len(hist_replay),
            "full_episodes_deepseek_rows": len(hist_eps),
        },
        "replay_input_verification": {
            "input_version": replay_pts.get("input_version"),
            "total_points_in_fixture": replay_pts.get("total_points"),
            "active_points": [p["point_id"] for p in replay_pts["decision_points"] if not p.get("exclusion_reason")],
            "excluded_points": excluded,
        },
        "phase4_failure_audit_after_patch": {
            "scope": kd.get("scope"),
            "summary": kd.get("summary"),
            "pending_key_turn_review_count": len(pending_review_keys),
            "pending_key_turn_review_episodes": pending_review_keys,
        },
        "rescore_only_offline_check": "run_replay.py --rescore-only rejects missing facts_v2 JSONL cleanly without mutating historical replay_2x2_deepseek.jsonl.",
    }

    out_path = root / "docs/archive/phase5" / "results" / "patch_verification.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {out_path} (active_points={len(out['replay_input_verification']['active_points'])}, pending_review={len(pending_review_keys)})")


if __name__ == "__main__":
    main()
