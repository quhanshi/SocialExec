"""Default is offline. Only the explicit game command may generate paid completions."""
import argparse
from contextlib import closing
from pathlib import Path
import time

from socialrsi.experiments.socialexec_loop import ledger
from . import batch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='op', required=True)
    sub.add_parser('dry', help='offline: scripted B/V pair on each native development task')
    for name in ('regression', 'status', 'replay', 'seal', 'balance', 'game'):
        p = sub.add_parser(name)
        p.add_argument('root', type=Path)
        if name == 'game':
            p.add_argument('--max-usd', required=True, type=batch.budget)
            p.add_argument('--per-game', type=int, choices=range(1,13), default=12)
            p.add_argument('--paired', action='store_true', help='include original Skill B in the same cap')
    a = parser.parse_args(argv)
    if a.op == 'dry':
        from . import dry
        ledger.log(**dry.run())
        return
    root = a.root.resolve()
    if a.op == 'game':
        batch.run(root, a.per_game, a.paired, a.max_usd)
    elif a.op == 'regression':
        from . import regression
        ledger.log(**regression.run(root))
    elif a.op in ('replay', 'seal'):
        getattr(batch, a.op)(root)
    elif a.op == 'balance':
        with closing(ledger.open_db(root, True)) as db:
            batch.design_from_db(db)
        ledger.poll(root)
    else:
        with closing(ledger.open_db(root, True)) as db:
            ledger.log(**batch.summary(db))
            for r in db.execute("SELECT scenario,game,turn,status,t FROM progress WHERE status!='done'"):
                print(*r[:4], round(time.time()-r[4]))


if __name__ == '__main__':
    try:
        main()
    except ledger.Halt as exc:
        raise SystemExit(str(exc)) from None
