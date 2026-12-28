"""CLI entrypoint for Phase 13 preview, Docker check, execution, and offline aggregation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[4]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.phase13.analysis import aggregate_phase13_results
from socialrsi.phase13.config import FROZEN_BUDGET
from socialrsi.phase13.runner import (
    DEFAULT_MANIFEST_PATH,
    build_preview_and_budget,
    load_phase13_manifest,
    run_phase13_batch,
)
from socialrsi.phase13.workspace import check_docker_sandbox_ready


def main() -> int:
    parser = argparse.ArgumentParser(description="SocialRSI Phase 13 2x2 runner & preview CLI.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument(
        "--stage",
        choices=["smoke16", "stage2_seed0", "stage3_seed1", "seed0_all", "all72"],
        default="all72",
    )
    parser.add_argument("--preview", action="store_true", help="Print zero-call schedule & cost preview.")
    parser.add_argument("--check-docker", action="store_true", help="Check Docker Linux sandbox readiness.")
    parser.add_argument("--execute", action="store_true", help="Actually invoke live LLM/judge APIs (requires --run-id).")
    parser.add_argument("--run-id", type=str, default="", help="Isolated run ID under docs/archive/phase13/runs/<run-id>.")
    parser.add_argument("--aggregate", action="store_true", help="Aggregate an existing docs/archive/phase13/runs/<run-id>/episodes.jsonl.")
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--json-out", action="store_true", help="Emit JSON output.")
    args = parser.parse_args()

    if args.check_docker:
        st = check_docker_sandbox_ready(FROZEN_BUDGET.docker_image)
        print(json.dumps(st, indent=2, ensure_ascii=False))
        return 0 if st.get("ready") else 1

    manifest = load_phase13_manifest(args.manifest)

    if args.aggregate:
        if not args.run_id:
            print("ERROR: --aggregate requires --run-id", file=sys.stderr)
            return 2
        run_dir = ROOT_DIR / "docs/archive/phase13" / "runs" / args.run_id
        ep_jsonl = run_dir / "episodes.jsonl"
        if not ep_jsonl.exists():
            print(f"ERROR: Not found: {ep_jsonl}", file=sys.stderr)
            return 2
        agg = aggregate_phase13_results(ep_jsonl, manifest)
        out_path = run_dir / "analysis.json"
        out_path.write_text(json.dumps(agg, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(agg, indent=2, ensure_ascii=False))
        return 0

    if args.execute:
        if not args.run_id:
            print("ERROR: --execute requires explicit --run-id", file=sys.stderr)
            return 2
        res = run_phase13_batch(
            run_id=args.run_id,
            stage=args.stage,
            manifest_path=args.manifest,
            root=ROOT_DIR,
            max_workers=args.max_workers,
            execute=True,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    # Default / --preview: strictly zero-call dry run
    preview = build_preview_and_budget(manifest, stage=args.stage, root=ROOT_DIR)
    if args.json_out:
        print(json.dumps(preview, indent=2, ensure_ascii=False))
    else:
        print(f"=== Phase 13 Zero-Call Preview ({preview['stage']}) ===")
        print(f"Model: {preview['model']} (reasoning_effort={preview['reasoning_effort']})")
        print(f"Judge: {preview['judge']}")
        print(f"SKILL: {preview['skill_path']} (sha256={preview['skill_sha256'][:12]}, match={preview['skill_sha256_matches_manifest']})")
        print(f"Episodes: {preview['episode_count']} | By stage: {preview['by_stage_counts']} | By arm: {preview['by_arm_counts']}")
        print(f"Est. API Calls: {preview['estimated_calls']}")
        print(f"Est. CI Cost (USD): {preview['estimated_cost_usd']}")
        print(f"Docker Sandbox Ready: {preview['docker_sandbox_status'].get('ready')} ({preview['docker_sandbox_status'].get('reason')})")
        print("Schedule blocks (deterministic shuffled arm order):")
        for blk in preview["schedule_blocks"]:
            print(f"  [{blk['stage_group']}] {blk['condition_id']} seed={blk['seed']} -> {blk['shuffled_arms']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
