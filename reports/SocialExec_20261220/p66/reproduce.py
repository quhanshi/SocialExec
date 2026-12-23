"""Rerun selected programs in fresh isolated guests, without local run caches or gateway requests."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from reports.SocialExec_20261220.p65.evaluate import Runner, advance, opening
from reports.SocialExec_20261220.p65.verify import execute, image_id, parse, start, suite, workspace
from socialrsi.workspace.paths import digest
from .core import GAMES, HERE, canonical, cases, read, work


def evaluate(case, package):
    task = case["task"]
    game = case["game"]
    name = package["lock"]["name"]
    image = package["image"]
    template = work(name)
    assert game == package["lock"]["game"] == template.benchmark
    assert template.sha256 == package["lock"]["sha256"]
    ws = workspace(task, template, image)
    assert "memory.json" not in ws.files
    decisions = []
    with opening(task) as (engine, state), closing(Runner(ws, image)) as guest:
        while not engine.is_terminal(state):
            turn = len(decisions) + 1
            view = start(ws, engine, state, turn)
            context_hash = digest(ws._inputs["context.json"])
            result, _ = guest.step(ws)
            action, report = parse(engine, state, ws.seat, view, result)
            decisions.append((turn, context_hash, report))
            advance(engine, state, action)
        outcome = engine.score(state)

    # Read the expected trajectory only after reaching a native terminal state.
    filename = canonical(case["pair"])[:16] + ".json"
    proof = read(HERE / "confirmations" / name / filename)
    assert proof["pair"] == case["pair"] and proof["package"] == canonical(package)
    assert proof["sha256"] == template.sha256 and proof["decisions"] == len(decisions)
    assert [(t["turn"], t["view_sha256"], t["report"]) for t in proof["turns"]] == decisions
    assert proof["score"] == outcome["primary_score"] and proof["end"] == outcome["termination_reason"]
    assert proof["text"] == case["text"]
    return len(decisions), proof["score"] - case["text"]


def main():
    if not __debug__:
        raise RuntimeError("Verification requires enabled assertions")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--games", nargs="+", choices=GAMES, default=GAMES)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    args = parser.parse_args()
    image = image_id()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for game in dict.fromkeys(args.games):
            package = read(HERE / "selected" / (game + ".json"))
            assert package["image"] == package["lock"]["image"] == image
            if game == "hanabi":
                assert package["hle_image"] == suite._docker_image_id("socialexec-hle:54e7959")
            planned = [c for c in cases() if c["game"] == game]
            task = planned[0]["task"]
            test_ws = workspace(task, work(package["lock"]["name"]), image)
            with opening(task) as (engine, state):
                start(test_ws, engine, state, 1)
                _, error = execute(test_ws, "python checks.py")
            if error:
                raise ValueError(error)
            futures = [pool.submit(evaluate, case, package) for case in planned]
            records = [future.result() for future in futures]
            for batch in ("original", "added"):
                delta = [d for c, (_, d) in zip(planned, records, strict=True) if c["batch"] == batch]
                group = package["scores"][batch]
                assert group["n"] == len(delta) and group["delta"] == sum(delta) / len(delta) > 0
            print(game, len(records), "games,", sum(n for n, _ in records), "decisions reproduced", flush=True)


if __name__ == "__main__":
    main()
