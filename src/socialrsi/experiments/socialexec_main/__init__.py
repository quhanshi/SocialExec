"""SocialExec with model-written policies, conditional execution and reversible local edits."""
from pathlib import Path

from .options import COMPARISONS, FLAGS, Options


def add_parser(commands):
    p = commands.add_parser("socialexec-main", help="SocialExec conditional delegation and paired native games")
    p.add_argument("task", choices=("materials","author","probe","screen","play","verify","status","settle","confirm","close","recover"))
    p.add_argument("--arm", choices=("program", "text", "full", "scope"), default="full",
                   help="full is the default, scope distinguishes one-off and lasting manual control")
    p.add_argument("--route", choices=("galaxy","second","pair","judge","sybil"))
    p.add_argument("--group", choices=("paired","extra","boards","roles","all"), default="paired")
    p.add_argument("--shard", choices=("free","paid","all"), default="all")
    p.add_argument("--cases", nargs="+")
    p.add_argument("--workers", type=int,
                   help="1..16 workers. Defaults to 16 for GalaxyWave/TokenKey DeepSeek calls, 6 otherwise.")
    opt = p.add_argument_group("optional mechanisms for play and verify (full or scope)")
    opt.add_argument("--shadow", action="store_true", help="allow a staged candidate to forecast across turns")
    opt.add_argument("--review-disagreement", action="store_true",
                     help="review differing active and preview actions (requires --shadow)")
    opt.add_argument("--read-runtime", action="store_true", help="allow Read on frozen runtime sources")
    opt.add_argument("--comparison", choices=COMPARISONS, help="enable the selected CompareActions capability")
    opt.add_argument("--workspace", type=Path, metavar="DIR",
                     help="single-task comparison extension with rules.py and unchanged tests.py")


def dispatch(args):
    from . import batch, budget, native
    task, route = args.task, args.route
    workers = args.workers
    if workers is None:
        uses_model = task in ("author", "probe") or (task == "play" and args.arm != "program")
        workers = native.plan.WORKERS if uses_model and route in budget.ROUTES else 6
    if not 1 <= workers <= 16:
        raise ValueError("workers must be 1..16")
    switches = {name: True for name in FLAGS if getattr(args, name, False)}
    if getattr(args, "comparison", None):
        switches["comparison"] = args.comparison
    workspace = getattr(args, "workspace", None)
    if switches or workspace is not None:
        if task not in ("play", "verify") or args.arm not in ("full", "scope"):
            raise ValueError("Optional mechanisms require play or verify with full or scope.")
        if workspace is not None and "comparison" not in switches:
            raise ValueError("--workspace requires --comparison.")
    if task == "status":
        from collections import Counter
        return dict(paid=budget.report(), episodes=Counter(p.parent.name for p in
                    (budget.ROOT/"episodes").glob("*/*.json")),
                    free_responses=sum(1 for _ in (budget.ROOT/"sybil/cache").rglob("*.json")))
    if task in {"author","probe","settle","confirm","close","recover"} and route not in budget.ROUTES:
        raise ValueError("Select a paid route explicitly")
    if task in ("settle","confirm","close","recover"):
        return budget.settle(route, close=task=="close", recover=task=="recover", confirm=task=="confirm")
    if task in ("play","verify"):
        options = Options(scope=args.arm == "scope", **switches) if switches else None
        cases = batch.choose(args.group, args.shard, args.cases)
        return batch.schedule(args.arm, cases, route, workers, verify=task=="verify",
                              options=options, workspace=workspace)
    native.plan.check_images()
    if task == "materials":
        return native.materials()
    if task == "author":
        from .author import author
        return author(route, workers)
    from .selection import probes, select
    if task == "probe":
        return dict(passed=probes(route, workers))
    if task == "screen":
        return select(workers)
    raise ValueError(task)
