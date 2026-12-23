"""Run the registered P66, P65 and R18 policies with independent fresh environments."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from functools import lru_cache
from time import monotonic

from reports.SocialExec_20261220.p65.evaluate import Runner
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, suite, workspace
from socialrsi.agents.social_tom.local_baselines import r18_suggestion

from .design import (GAMES, HERE, P66, PRIOR, ROOT, RUN, STRATEGIES, canonical, design, frozen,
                     read, sha256_file, work)
from .world import advance, opening, outcome, record, records

POLICIES = ("p66", "p65", "r18")


@lru_cache(maxsize=None)
def policy(game, arm):
    obj = work((STRATEGIES if arm == "p66" else PRIOR)[game])
    assert obj.sha256 == design()["strategies"][game][arm]
    return obj


def lock():
    images = dict(environment=suite._docker_image_id("socialexec-hle:54e7959"), guest=image_id())
    assert images["environment"] == read(P66 / "selected/hanabi.json")["hle_image"]
    spec = design()
    assert all(row["guest"] == images["guest"] for row in spec["strategies"].values())
    files = [HERE / n for n in ("world.py", "local.py", "archive.py", "design.json")]
    files += [P66.parent / "p65" / n for n in ("verify.py", "evaluate.py")]
    src = ROOT / "src/socialrsi"
    files += [src / "adapters/benchmarks" / g / "adapter.py" for g in GAMES]
    files += [src / "agents/social_tom/local_baselines.py", src / "workspace/ct_offers.py"]
    files += sorted((src / "agents/social_tom/deliberation").glob("*.py"))
    return frozen(HERE / "local_lock.json", dict(images=images, files={
        x.relative_to(ROOT).as_posix(): sha256_file(x) for x in files
    }))


def path_for(task, arm):
    return RUN / "local" / arm / (canonical(task["pair_key"])[:20] + ".json")


def game_record(job):
    case, arm, image, signature = job
    t = case["task"]
    game = t["benchmark"]
    path = path_for(t, arm)
    if path.exists():
        cached = read(path)
        assert cached["signature"] == signature and cached["pair"] == t["pair_key"]
        return cached
    seat = t["evaluated_seat"]
    moves, extras, evidence = [], [], []
    with ExitStack() as stack:
        engine, state = stack.enter_context(opening(t))
        if arm != "r18":
            ws = workspace(t, policy(game, arm), image)
            assert "memory.json" not in ws.files
            guest = stack.enter_context(closing(Runner(ws, image)))
        while not engine.is_terminal(state):
            assert engine.current_actor(state) == seat
            turn = len(moves) + 1
            if arm == "r18":
                move = r18_suggestion(engine, state, seat, turn)
            else:
                view = start(ws, engine, state, turn)
                raw, _ = guest.step(ws)
                action, report = parse(engine, state, seat, view, raw)
                move = action.payload
                evidence.append(canonical(report))
            extras.append(advance(engine, state, seat, move))
            moves.append(move)
        score, end = outcome(engine, state)
    blob = record(t, arm, moves, extras, score, end)
    blob.update(signature=signature, reports_sha256=canonical(evidence) if evidence else None)
    return frozen(path, blob)


def run():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    parser.add_argument("--games", choices=GAMES, nargs="+", default=GAMES)
    parser.add_argument("--arms", choices=POLICIES, nargs="+", default=POLICIES)
    args = parser.parse_args()
    assert __debug__
    seal = lock()
    signature = canonical(seal)
    image = seal["images"]["guest"]
    items = records()
    started = monotonic()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for game in args.games:
            for arm in args.arms:
                jobs = [(r, arm, image, signature) for r in items if r["task"]["benchmark"] == game
                        and (r["panel"] == "new" or arm == "p66")]
                jobs.sort(key=lambda j: (j[0]["wave"] != "core", j[0]["panel"] != "archive",
                                         j[0]["wave"] is None))
                for i, result in enumerate(pool.map(game_record, jobs), 1):
                    if i % 20 == 0 or i == len(jobs):
                        print(game, arm, i, "/", len(jobs), "complete", round(monotonic()-started, 1), flush=True)


if __name__ == "__main__":
    run()
