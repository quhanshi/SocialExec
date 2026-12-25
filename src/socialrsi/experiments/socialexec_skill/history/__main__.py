"""Local checks and one explicitly budgeted, resumable, paired development screen."""
import argparse
from contextlib import closing
from pathlib import Path
import time

from socialrsi.experiments.socialexec_loop import ledger, plan
from . import batch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    sub.add_parser("dry", help="local scripted decisions on all three games")
    for op in ("regression", "status", "game", "replay", "report", "seal"):
        p = sub.add_parser(op)
        p.add_argument("root", type=Path)
        if op == "game":
            p.add_argument("--max-usd", required=True, type=batch.budget)
            p.add_argument("--per-game", type=int, choices=range(1, 13), default=12)
            p.add_argument("--task", choices=("all", *plan.PANEL), default="all")
    a = parser.parse_args(argv)
    if a.op == "dry":
        from . import dry
        ledger.log(**dry.run())
        return
    root = a.root.resolve()
    if a.op == "game":
        batch.run(root, a.per_game, a.task, a.max_usd)
    elif a.op == "regression":
        from . import regression
        ledger.log(**regression.run(root))
    elif a.op == "replay":
        batch.replay(root)
    elif a.op == "seal":
        batch.seal(root)
    elif a.op == "report":
        from . import report
        ledger.log(**report.run(root))
    else:
        with closing(ledger.open_db(root, True)) as db:
            ledger.log(**batch.summary(db))
            for r in db.execute("SELECT scenario,game,turn,status,t FROM progress WHERE status!='done'"):
                print(*r[:4], round(time.time()-r[4]))


if __name__ == "__main__":
    try:
        main()
    except ledger.Halt as exc:
        raise SystemExit(str(exc)) from None
