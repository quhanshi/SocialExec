"""SocialExec with model-written policies, conditional execution and reversible local edits."""


def add_parser(commands):
    p = commands.add_parser("socialexec-main", help="SocialExec conditional delegation and paired native games")
    p.add_argument("task", choices=("materials","author","probe","screen","play","verify","status","settle","confirm","close","recover"))
    p.add_argument("--arm", choices=("program","text","main","full","intent","scope"), default="full",
                   help="full is the current method, main preserves the initial 36-game pilot")
    p.add_argument("--route", choices=("galaxy","second","pair","judge","sybil"))
    p.add_argument("--group", choices=("paired","extra","boards","roles","all"), default="paired")
    p.add_argument("--shard", choices=("free","paid","all"), default="all")
    p.add_argument("--cases", nargs="+")
    p.add_argument("--workers", type=int, default=6)


def dispatch(args):
    from . import batch, budget, native
    task, route = args.task, args.route
    if not 1 <= args.workers <= 16:
        raise ValueError("workers must be 1..16")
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
        cases = batch.choose(args.group, args.shard, args.cases)
        return batch.schedule(args.arm, cases, route, args.workers, verify=task=="verify")
    native.plan.check_images()
    if task == "materials":
        return native.materials()
    if task == "author":
        from .author import author
        return author(route, args.workers)
    from .selection import probes, select
    if task == "probe":
        return dict(passed=probes(route, args.workers))
    if task == "screen":
        return select(args.workers)
    raise ValueError(task)
