"""Attribute every actual override to a change in the frozen P66 continuation.

For deviation i replay the exact live prefix through i, then follow the original
advisor to termination. Adjacent differences telescope to live minus direct.
This measures policy-dependent path changes, not hypothetical future LLM calls.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from reports.SocialExec_20261220.p65.evaluate import Runner
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p69.verify import check_view
from .archive import records
from .design import HERE, RUN, canonical, frozen, key, panel, read, references, sha256_file


def suffix(case, turns, through):
    spec = case.task.manifest_entry()
    ws = workspace(spec, case.template, case.image)
    path = []
    with world.opening(spec) as (engine, state), closing(Runner(ws, case.image)) as guest:
        while not engine.is_terminal(state):
            i = len(path)
            view = start(ws, engine, state, i + 1)
            raw, _ = guest.step(ws)
            move, report = parse(engine, state, ws.seat, view, raw)
            choice = move.payload
            if i <= through:
                t = turns[i]
                check_view(engine, state, ws.seat, t)
                assert canonical(report) == t["report_hash"] and choice == t["advice"]
                choice = t["action"]
            effects = world.advance(engine, state, ws.seat, choice)
            if i <= through:
                assert effects == turns[i]["effects"]
            path.append(choice)
        assert len(path) > through
        score, end = world.outcome(engine, state)
    return dict(score=score, end=end, steps=len(path), moves_sha256=canonical(path))


def series(case, direct, row, root=RUN):
    assert row["pair"] == case.pair and row["workspace"] == case.template.sha256
    turns = row["turns"]
    overrides = [i for i, t in enumerate(turns) if t["action"] != t["advice"]]
    before = direct["score"]
    records = []
    if not overrides:
        assert row["score"] == before and direct["moves"] == [t["action"] for t in turns]
    for n, idx in enumerate(overrides, 1):
        t = turns[idx]
        if n == len(overrides):
            # The observed suffix is already exactly the original policy. It is independently rescored.
            out = dict(score=row["score"], end=row["end"], steps=len(turns),
                       moves_sha256=canonical([x["action"] for x in turns]))
        else:
            prefix = [x["action"] for x in turns[:idx+1]]
            stamp = canonical([sha256_file(HERE / "prefix.py"), case.pair, case.template.sha256,
                               case.image, t["view"], prefix])
            file = root / "suffix" / (stamp + ".json")
            if not file.exists():
                frozen(file, dict(stamp=stamp, result=suffix(case, turns, idx)))
            data = read(file)
            assert data["stamp"] == stamp
            out = data["result"]
        after = out["score"]
        payoff = t["effects"].get("payoff")
        same_round = 2 * payoff if payoff is not None else None
        records.append(dict(key=row["key"], game=case.game, item=case.task.item_id, seat=case.task.evaluated_seat,
                            override=n, turn=idx+1, prior_score=before, prefix_score=after, delta=after-before,
                            same_round=same_round, later=after-before-same_round if same_round is not None else None,
                            direct=direct["score"], actual=row["score"], end=out["end"],
                            steps=out["steps"], moves_sha256=out["moves_sha256"]))
        before = after
    assert sum(r["delta"] for r in records) == row["score"] - direct["score"]
    return records


def main():
    cases = panel()
    assert image_id() == cases[0].image
    refs, saved = references(cases), records()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(series, c, refs[c.pair, "p66"], saved[key(c, "adaptive")]) for c in cases]
        rows = [r for future in futures for r in future.result()]
    save_table(HERE / "prefix.csv", rows)
    for c in cases:
        changes = [r for r in rows if r["key"].startswith(f"{c.index:02d}_")]
        if changes:
            print(c.task.item_id, c.task.evaluated_seat, [(r["turn"], r["delta"]) for r in changes])


if __name__ == "__main__":
    main()
