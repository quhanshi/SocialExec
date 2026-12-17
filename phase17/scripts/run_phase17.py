#!/usr/bin/env python3
"""Preview/build/offline smoke/run the native CI dual-sandbox pilot."""
import argparse
import json
from pathlib import Path
import sys
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))

from socialrsi.adapters.models.config import CI_MODELS, DEFAULT_MODEL
from socialrsi.experiments import social_interaction as runner
from socialrsi.adapters.benchmarks.ci.dual_workspace import ARM_MODES


def smoke():
    return runner.smoke(ROOT)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    cmds=p.add_subparsers(dest="command",required=True)
    for name in ("preview","run"):
        c=cmds.add_parser(name)
        c.add_argument("--dimensions",nargs="+",choices=runner.DIMENSIONS)
        c.add_argument("--stage",choices=("all", *runner.SCREENS, *runner.FULL_SCREENS),default="all")
        c.add_argument("--scenarios",nargs="+",help="Explicit official scenario names, for targeted engineering rechecks")
        c.add_argument("--arms",nargs="+",choices=tuple(ARM_MODES),default=None)
        c.add_argument("--seeds",nargs="+",type=int)
        c.add_argument("--model",default=DEFAULT_MODEL,choices=CI_MODELS)
        c.add_argument("--effort",choices=("low","high"),default="low")
        c.add_argument("--limit-per-dimension",type=int)
        c.add_argument("--shuffle-seed",type=int,default=1701)
        if name=="run":
            c.add_argument("--run-id",required=True)
            c.add_argument("--max-balance-drop",required=True,help="Account drawdown cap in the balance API unit")
            c.add_argument("--max-tokens",type=int,default=None,help="Optional total input + output token cap (default off)")
            c.add_argument("--concurrency",type=int,default=8)
            c.add_argument("--max-concurrency",type=int,default=24)
            c.add_argument("--docker-concurrency",type=int,default=4)
            c.add_argument("--no-progress",action="store_true")
    build=cmds.add_parser("build-image")
    build.add_argument("--base-image",help="Override base; default prefers local socialrsi-bash:py312")
    build.add_argument("--pip-index-url",help="Optional public PyPI mirror (no credentials)")
    cmds.add_parser("smoke")
    s=cmds.add_parser("summary")
    s.add_argument("run_dir",type=Path)
    s.add_argument("--initiative-reference", type=Path, help="Completed initiative12 directory (228 episodes)")
    args=p.parse_args()
    try:
        if args.command=="build-image":
            result=runner.build_image(base_image=args.base_image,pip_index_url=args.pip_index_url)
        elif args.command=="smoke":
            result=smoke()
        elif args.command=="summary":
            result=runner.summary(args.run_dir)
            if args.initiative_reference:
                result["cross_batch_initiative"] = runner.initiative_comparison(
                    args.run_dir, args.initiative_reference)
        else:
            tasks=runner.plan(dimensions=args.dimensions,arms=args.arms,seeds=args.seeds,
                 model=args.model,effort=args.effort,limit_per_dimension=args.limit_per_dimension,
                 shuffle_seed=args.shuffle_seed,stage=args.stage,scenarios=args.scenarios)
            if args.command=="preview":
                result=runner.preview(tasks)
            else:
                result=runner.execute(tasks,run_id=args.run_id,max_balance_drop=args.max_balance_drop,max_tokens=args.max_tokens,
                     concurrency=args.concurrency,max_concurrency=args.max_concurrency,
                     docker_concurrency=args.docker_concurrency,
                     show_progress=not args.no_progress)
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        p.exit(2,f"Phase17: {exc}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))
    return int(bool(result.get("error_count")))


if __name__=="__main__":
    raise SystemExit(main())
