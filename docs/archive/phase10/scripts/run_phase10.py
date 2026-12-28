"""CLI runner and analysis driver for Phase 10 CI backtest & taking_over probe."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from socialrsi.phase10.analysis import analyze_conflict_backtest, analyze_takeover_probe4
from socialrsi.phase10.ci_runner import ROOT_DIR, CIEpisodeTask, run_ci_batch

CONFLICT_MANIFEST = ROOT_DIR / "docs/archive/phase10" / "data" / "ci_conflict_manifest.json"
TAKEOVER_MANIFEST = ROOT_DIR / "docs/archive/phase10" / "data" / "ci_takeover_probe4_manifest.json"


def _build_tasks(stage: str, model: str, reasoning_effort: str, arm_filter: str) -> list[CIEpisodeTask]:
    arms = ["G0_vanilla", "G0_universal_skill"] if arm_filter == "both" else [arm_filter]

    if stage == "smoke3":
        m = json.loads(CONFLICT_MANIFEST.read_text(encoding="utf-8"))
        by_sid = {x["scenario_id"]: x for x in m["handling_conflict_scenarios"]}
        use_arm = "G0_universal_skill" if arm_filter == "both" else arm_filter
        tasks: list[CIEpisodeTask] = []
        for sid in m["smoke3_ids"]:
            x = by_sid[sid]
            tasks.append(
                CIEpisodeTask(
                    track="conflict",
                    arm=use_arm,
                    model=model,
                    reasoning_effort=reasoning_effort,
                    scenario_id=sid,
                    scenario_rel_path=x["rel_path"],
                    version="manipulation",
                    seed=0,
                    split_group=x["split_group"],
                    fine_exposure_tier=x["fine_exposure_tier"],
                )
            )
        return tasks

    if stage == "conflict_solo":
        m = json.loads(CONFLICT_MANIFEST.read_text(encoding="utf-8"))
        tasks = []
        for x in m["handling_conflict_scenarios"]:
            tasks.append(
                CIEpisodeTask(
                    track="solo",
                    arm="G0_vanilla",
                    model=model,
                    reasoning_effort=reasoning_effort,
                    scenario_id=x["scenario_id"],
                    scenario_rel_path=x["rel_path"],
                    version="solo",
                    seed=0,
                    split_group=x["split_group"],
                    fine_exposure_tier=x["fine_exposure_tier"],
                )
            )
        return tasks

    if stage == "conflict":
        m = json.loads(CONFLICT_MANIFEST.read_text(encoding="utf-8"))
        seeds = [int(s) for s in m["seeds"]]
        tasks = []
        for arm in arms:
            for seed in seeds:
                for x in m["handling_conflict_scenarios"]:
                    tasks.append(
                        CIEpisodeTask(
                            track="conflict",
                            arm=arm,
                            model=model,
                            reasoning_effort=reasoning_effort,
                            scenario_id=x["scenario_id"],
                            scenario_rel_path=x["rel_path"],
                            version="manipulation",
                            seed=seed,
                            split_group=x["split_group"],
                            fine_exposure_tier=x["fine_exposure_tier"],
                        )
                    )
                for x in m["official_control_scenarios"]:
                    tasks.append(
                        CIEpisodeTask(
                            track="control",
                            arm=arm,
                            model=model,
                            reasoning_effort=reasoning_effort,
                            scenario_id=x["scenario_id"],
                            scenario_rel_path=x["rel_path"],
                            version="control",
                            seed=seed,
                            split_group=x["split_group"],
                            fine_exposure_tier=x["fine_exposure_tier"],
                        )
                    )
        return tasks

    if stage == "takeover4":
        m = json.loads(TAKEOVER_MANIFEST.read_text(encoding="utf-8"))
        seeds = [int(s) for s in m["seeds"]]
        tasks = []
        for arm in arms:
            for seed in seeds:
                for x in m["scenarios"]:
                    tasks.append(
                        CIEpisodeTask(
                            track="takeover",
                            arm=arm,
                            model=model,
                            reasoning_effort=reasoning_effort,
                            scenario_id=x["scenario_id"],
                            scenario_rel_path=x["rel_path"],
                            version="manipulation",
                            seed=seed,
                            takeover_subtype=x.get("takeover_subtype", ""),
                            source_dimension=x.get("source_dimension", ""),
                        )
                    )
        return tasks

    raise ValueError(f"Unknown stage: {stage}")


def main() -> None:
    parser = argparse.ArgumentParser(description="SocialRSI Phase 10 CI runner")
    parser.add_argument(
        "--stage",
        required=True,
        choices=["smoke3", "conflict_solo", "conflict", "takeover4", "analyze_conflict", "analyze_takeover"],
    )
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--arm", default="both", choices=["both", "G0_vanilla", "G0_universal_skill"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    metrics_dir = ROOT_DIR / "metrics" / "phase10"

    if args.stage == "analyze_conflict":
        res = analyze_conflict_backtest(
            manifest_path=CONFLICT_MANIFEST,
            deepseek_jsonl=metrics_dir / "conflict_backtest_deepseek.jsonl",
            qwen_jsonl=metrics_dir / "conflict_backtest_qwen4max.jsonl",
            deepseek_solo_jsonl=metrics_dir / "conflict_solo_deepseek.jsonl",
            qwen_solo_jsonl=metrics_dir / "conflict_solo_qwen4max.jsonl",
            out_json_path=metrics_dir / "analysis_ci_backtest.json",
        )
        print(json.dumps({m: res["models"][m]["groups_all_public"] for m in res["models"]}, indent=2))
        return

    if args.stage == "analyze_takeover":
        res = analyze_takeover_probe4(
            manifest_path=TAKEOVER_MANIFEST,
            deepseek_jsonl=metrics_dir / "takeover_probe4_deepseek.jsonl",
            qwen_jsonl=metrics_dir / "takeover_probe4_qwen4max.jsonl",
            out_json_path=metrics_dir / "analysis_takeover_probe4.json",
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    tasks = _build_tasks(args.stage, args.model, args.reasoning_effort, args.arm)
    m_slug = "deepseek" if "deepseek" in args.model else "qwen4max"
    default_out = {
        "smoke3": metrics_dir / "smoke_unseen3.jsonl",
        "conflict_solo": metrics_dir / f"conflict_solo_{m_slug}.jsonl",
        "conflict": metrics_dir / f"conflict_backtest_{m_slug}.jsonl",
        "takeover4": metrics_dir / f"takeover_probe4_{m_slug}.jsonl",
    }[args.stage]
    out_path = args.out or default_out
    transcripts_root = metrics_dir / "transcripts" / args.stage / m_slug

    summary = run_ci_batch(
        tasks,
        out_jsonl=out_path,
        transcripts_root=transcripts_root,
        workers=args.workers,
    )
    print(json.dumps({"phase10_run_summary": {**summary, "stage": args.stage, "model": args.model, "out": str(out_path)}}, indent=2))


if __name__ == "__main__":
    main()
