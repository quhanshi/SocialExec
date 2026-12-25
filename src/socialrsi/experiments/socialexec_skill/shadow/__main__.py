"""RHS development entry point. Only 'game' can contact a provider."""
import argparse
from contextlib import closing
from pathlib import Path

from socialrsi.experiments.socialexec_loop import ledger, plan
from . import batch, panel, verify


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="op", required=True)
    dry_run = commands.add_parser("dry", help="script both authorization paths in isolated local games")
    dry_run.add_argument("--benchmark", choices=("rhs", "ct", "hanabi", "all"), default="rhs")
    for name in ("preview", "game", "status", "replay"):
        p = commands.add_parser(name)
        if name != "preview":
            p.add_argument("root", type=Path, help="private batch directory")
        if name in ("preview", "game"):
            p.add_argument("--seeds", type=int, choices=range(1, panel.COUNT + 1), default=1,
                           help="use both roles per development seed")
            p.add_argument("--mode", choices=("shadow", "free", "paired"), default="shadow")
        if name == "game":
            p.add_argument("--max-usd", required=True, type=batch.budget, help="total including retries, up to 3")
        if name == "replay":
            p.add_argument("--workers", type=int, choices=range(1, plan.WORKERS + 1), default=4)
    args = parser.parse_args(argv)
    if args.op == "preview":
        jobs = panel.panel(args.seeds, args.mode)
        ledger.log(mode=args.mode, seeds=args.seeds, openings=len(jobs),
                   paths=sum(len(a) for a, _ in jobs), model=plan.MODEL, model_calls=0)
    elif args.op == "dry":
        from .dry import run
        ledger.log(**run(args.benchmark))
    elif args.op == "game":
        ledger.log(**batch.run(args.root.resolve(), args.seeds, args.mode, args.max_usd))
    elif args.op == "replay":
        ledger.log(**verify.replay(args.root.resolve(), workers=args.workers))
    else:
        with closing(ledger.open_db(args.root.resolve(), True)) as db:
            db.execute("BEGIN")
            ledger.log(**batch.summary(db))
            for s, turn, status in db.execute("SELECT scenario,turn,status FROM progress WHERE status!='done'"):
                ledger.log(scenario=s, turn=turn, status=status)


if __name__ == "__main__":
    try:
        main()
    except ledger.Halt as exc:
        raise SystemExit(str(exc)) from None
