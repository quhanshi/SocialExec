"""Phase 14 CLI entrypoint with zero-call preview defaults, replay ablation, and offline aggregation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from socialrsi.phase13.workspace import check_docker_sandbox_ready
from socialrsi.phase14.analysis import aggregate_phase14_run
from socialrsi.phase14.replay_ablation import build_replay_preview, run_replay_ablation
from socialrsi.phase14.runner import build_preview_and_budget, load_phase14_manifest, run_phase14_batch


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 14 runner & analyzer (defaults to zero-call preview).")
    parser.add_argument("--run-id", default="p14_r1", help="Run directory name under phase14/runs/.")
    parser.add_argument("--stage", default="all88", choices=["smoke16", "remaining72", "all88"], help="Stage slice.")
    parser.add_argument("--manifest", default=None, help="Optional path to phase14_manifest.json.")
    parser.add_argument("--concurrency", type=int, default=16, help="Initial global worker concurrency.")
    parser.add_argument("--max-concurrency", type=int, default=24, help="Upper adaptive concurrency cap.")
    parser.add_argument("--docker-concurrency", type=int, default=6, help="Max concurrent Docker sandboxes.")
    parser.add_argument("--max-budget", type=float, default=100.0, help="Hard USD budget cap.")
    parser.add_argument("--preview", action="store_true", help="Print zero-call execution plan and cost preview.")
    parser.add_argument("--preview-replay", action="store_true", help="Print Section 4 replay ablation preview (42 calls).")
    parser.add_argument("--replay", action="store_true", help="Run/preview Section 4 6-branch replay ablation.")
    parser.add_argument("--check-docker", action="store_true", help="Check Docker sandbox readiness without API calls.")
    parser.add_argument("--aggregate", action="store_true", help="Run offline aggregation on --run-id.")
    parser.add_argument("--execute", action="store_true", help="Actually execute live LLM API calls (never implied).")
    args = parser.parse_args()

    if args.check_docker:
        print(json.dumps(check_docker_sandbox_ready(), indent=2, ensure_ascii=False))
        return 0

    if args.aggregate:
        run_dir = ROOT_DIR / "phase14" / "runs" / args.run_id
        res = aggregate_phase14_run(run_dir, write_outputs=True)
        print(json.dumps({
            "run_dir": res["run_dir"],
            "valid_episodes": res["valid_episodes"],
            "error_records": res["error_records"],
            "transfer_comparisons": res["transfer_primary"]["comparisons"],
            "old_hard_all8": res["old_hard_and_checks"]["old_hard_all8"],
        }, indent=2, ensure_ascii=False))
        return 0

    if args.preview_replay or (args.replay and not args.execute):
        print(json.dumps(build_replay_preview(root=ROOT_DIR), indent=2, ensure_ascii=False))
        return 0

    if args.replay and args.execute:
        res = run_replay_ablation(
            run_id=args.run_id,
            root=ROOT_DIR,
            initial_concurrency=args.concurrency,
            max_concurrency=args.max_concurrency,
            max_budget_usd=args.max_budget,
            execute=True,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    manifest_path = Path(args.manifest) if args.manifest else None
    if args.preview or not args.execute:
        manifest = load_phase14_manifest(manifest_path)
        preview = build_preview_and_budget(
            manifest,
            stage=args.stage,
            concurrency=args.concurrency,
            docker_concurrency=args.docker_concurrency,
            root=ROOT_DIR,
        )
        print(json.dumps({"mode": "preview_only", **preview}, indent=2, ensure_ascii=False))
        return 0

    res = run_phase14_batch(
        run_id=args.run_id,
        stage=args.stage,
        manifest_path=manifest_path,
        root=ROOT_DIR,
        initial_concurrency=args.concurrency,
        max_concurrency=args.max_concurrency,
        docker_concurrency=args.docker_concurrency,
        max_budget_usd=args.max_budget,
        execute=True,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
