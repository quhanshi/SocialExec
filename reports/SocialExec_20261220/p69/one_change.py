"""Exploratory check: retain only the first action differing from P67, then revert to P66.

This is a frozen-policy continuation, not a new LLM trajectory. It never loads model
credentials, never executes model commands, and uses only the original, isolated guest.
"""
from __future__ import annotations

from contextlib import closing

from reports.SocialExec_20261220.p65.evaluate import Runner
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from .design import ARMS, HERE, ROOT, RUN, canonical, frozen, panel, read, references, sha256_file
from .verify import check_view


def first_change(turns, reference):
    for i, (t, move) in enumerate(zip(turns, reference)):
        if t["action"] != move:
            return i
    assert len(turns) == len(reference)
    return None


def continuation(case, direct, turns, split):
    """Regenerate P66 memory causally. Override one physical action, never feed in future evidence."""
    spec = case.task.manifest_entry()
    seat = case.task.evaluated_seat
    ws = workspace(spec, case.template, case.image)
    assert "memory.json" not in ws.files
    path = []
    with world.opening(spec) as (engine, state), closing(Runner(ws, case.image)) as guest:
        while not engine.is_terminal(state):
            i = len(path)
            if i <= split:
                check_view(engine, state, seat, turns[i])
            view = start(ws, engine, state, i + 1)
            raw, _ = guest.step(ws)
            move, _ = parse(engine, state, seat, view, raw)
            choice = move.payload
            if i <= split:
                assert choice == direct["moves"][i], (case.pair, i+1)
            if i == split:
                choice = turns[i]["action"]
                assert choice != move.payload
            effect = world.advance(engine, state, seat, choice)
            if i <= split:
                assert choice == turns[i]["action"] and effect == turns[i]["effects"]
            path.append(choice)
        score, end = world.outcome(engine, state)
    assert len(path) > split
    return dict(score=score, end=end, steps=len(path), moves_sha256=canonical(path))


def diagnose(case, arm, row, direct, stamp):
    assert row["pair"] == case.pair and row["opening"] == direct["opening"]
    assert row["workspace"] == case.template.sha256 and row["key"] == case.key(arm)
    turns = row["turns"]
    i = first_change(turns, direct["moves"])
    seen = [t["action"] for t in turns]
    if i is None:
        assert row["score"] == direct["score"] and canonical(seen) == direct["moves_sha256"]
        source = "identical"
        result = dict(score=direct["score"], end=direct["end"], steps=len(seen), moves_sha256=canonical(seen))
    elif i == len(turns) - 1:
        # The observed environment already terminated on this action or on the partner reply.
        source = "terminal"
        result = dict(score=row["score"], end=row["end"], steps=len(seen), moves_sha256=canonical(seen))
    else:
        source = "continuation"
        signature = canonical([stamp, case.pair, case.template.sha256, direct["moves_sha256"],
                               turns[i]["view"], seen[:i+1]])
        cache = RUN / "diagnostic" / (signature + ".json")
        if not cache.exists():
            frozen(cache, dict(signature=signature, result=continuation(case, direct, turns, i)))
        saved = read(cache)
        assert saved["signature"] == signature
        result = saved["result"]
    return dict(key=row["key"], game=case.game, item=case.task.item_id, arm=arm, source=source,
                split=i+1 if i is not None else None,
                direct_advice=turns[i]["advice"] == direct["moves"][i] if i is not None else None,
                direct=direct["score"], once=result["score"], live=row["score"],
                once_direct=result["score"]-direct["score"], live_once=row["score"]-result["score"],
                once_steps=result["steps"], once_end=result["end"],
                same_as_live=result["moves_sha256"] == canonical(seen),
                once_moves_sha256=result["moves_sha256"])


def main():
    cases = panel()
    refs = references(cases)
    seal = read(HERE / "preflight.json")
    assert seal == read(RUN / "frozen_manifest.json")
    assert image_id() == seal["protocol"]["images"]["guest"]
    assert all(sha256_file(ROOT / p) == h for p, h in seal["protocol"]["inputs"].items())
    files = [HERE / "one_change.py", HERE / "verify.py", HERE.parent / "p65/evaluate.py",
             HERE.parent / "p65/verify.py", ROOT / "src/socialrsi/agents/social_tom/local_baselines.py"]
    stamp = canonical([seal["protocol"], [sha256_file(p) for p in files]])
    rows = []
    for c in cases:
        for a in ARMS:
            path = RUN / "finished" / (c.key(a) + ".json")
            if not path.exists():
                continue
            row = read(path)
            if row["score"] is None:
                continue
            result = diagnose(c, a, row, refs[c.pair, "p66"], stamp)
            rows.append(result)
            if result["source"] == "continuation":
                print(result["key"], "split", result["split"], "direct / once / live",
                      result["direct"], result["once"], result["live"], flush=True)
    if rows:
        save_table(HERE / "one_change.csv", rows)
    print("Checked", len(rows), "scored episodes")


if __name__ == "__main__":
    main()
