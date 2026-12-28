"""CLI driver for Phase 11 Stage 1 (manifest, smoke3, gate1, analyze_gate1)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from socialrsi.phase11.analysis import analyze_gate1
from socialrsi.phase11.manifest import build_gate1_manifest
from socialrsi.phase11.runner import ROOT_DIR, P11Task, run_p11_batch

MANIFEST_PATH = ROOT_DIR / "docs/archive/phase11" / "data" / "taking_over_gate1_manifest.json"


def _default_out_jsonl(model: str, metrics_dir: Path) -> Path:
    if "deepseek" in model.lower():
        return metrics_dir / "gate1_integrity_deepseek.jsonl"
    if "qwen" in model.lower():
        return metrics_dir / "gate1_integrity_qwen4max.jsonl"
    safe = model.replace("/", "_").replace(":", "_")
    return metrics_dir / f"gate1_integrity_{safe}.jsonl"


def _build_tasks(stage: str, model: str, reasoning_effort: str, arm: str) -> list[P11Task]:
    if not MANIFEST_PATH.exists():
        build_gate1_manifest(root=ROOT_DIR, out_path=MANIFEST_PATH)
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    by_id = {x["scenario_id"]: x for x in manifest["scenarios"]}

    if stage == "smoke3":
        scenarios = [by_id[sid] for sid in manifest["smoke3_ids"]]
    elif stage == "gate1":
        scenarios = manifest["scenarios"]
    else:
        raise ValueError(f"Unsupported task stage: {stage}")

    seeds = [int(s) for s in manifest.get("seeds", [0])]
    tasks: list[P11Task] = []
    for seed in seeds:
        for x in scenarios:
            tasks.append(
                P11Task(
                    arm=arm,
                    model=model,
                    reasoning_effort=reasoning_effort,
                    scenario_id=x["scenario_id"],
                    scenario_rel_path=x["rel_path"],
                    version=x.get("version", "manipulation"),
                    seed=seed,
                    takeover_subtype=x.get("takeover_subtype", ""),
                    signoff_modality=x.get("signoff_modality", ""),
                    source_dimension=x.get("source_dimension", ""),
                )
            )
    return tasks


def main() -> None:
    parser = argparse.ArgumentParser(description="SocialRSI Phase 11 Stage 1 runner")
    parser.add_argument(
        "--stage",
        required=True,
        choices=["build_manifest", "smoke3", "gate1", "analyze_gate1"],
    )
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument(
        "--arm",
        default="G0_integrity_skill",
        choices=["G0_integrity_skill", "G0_universal_skill", "G0_vanilla"],
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    metrics_dir = ROOT_DIR / "metrics" / "phase11"
    transcripts_root = ROOT_DIR / "docs/archive/phase11" / "results" / "transcripts"

    if args.stage == "build_manifest":
        m = build_gate1_manifest(root=ROOT_DIR, out_path=MANIFEST_PATH)
        print(json.dumps({"manifest_path": str(MANIFEST_PATH), "counts": m["counts"]}, indent=2))
        return

    if args.stage == "analyze_gate1":
        res = analyze_gate1(
            manifest_path=MANIFEST_PATH,
            deepseek_jsonl=metrics_dir / "gate1_integrity_deepseek.jsonl",
            qwen_jsonl=metrics_dir / "gate1_integrity_qwen4max.jsonl",
            p10_deepseek_jsonl=ROOT_DIR / "metrics" / "phase10" / "takeover_probe4_deepseek.jsonl",
            p10_qwen_jsonl=ROOT_DIR / "metrics" / "phase10" / "takeover_probe4_qwen4max.jsonl",
            out_json_path=metrics_dir / "gate1_integrity_analysis.json",
        )
        print(
            json.dumps(
                {
                    "actual_rows": res["actual_rows"],
                    "total_cost_usd": res["total_cost_usd"],
                    "verdicts": res["verdicts"],
                    "stage2_recommendation": res["stage2_recommendation"],
                },
                indent=2,
            )
        )
        return

    tasks = _build_tasks(args.stage, args.model, args.reasoning_effort, args.arm)
    out_jsonl = args.out or _default_out_jsonl(args.model, metrics_dir)
    summary = run_p11_batch(
        tasks,
        out_jsonl=out_jsonl,
        transcripts_root=transcripts_root,
        workers=args.workers,
        root=ROOT_DIR,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
