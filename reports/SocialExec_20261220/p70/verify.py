"""Verify native states, actions, scores and single-decision alternatives with no inference."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p65.diagnose import native
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p69.verify import check_view, resolve

from .archive import records
from .design import ARMS, HERE, RUN, canonical, finished, key, panel, read, references
from .run import branch


def verify(case, row, direct):
    spec, seat = case.task.manifest_entry(), case.task.evaluated_seat
    assert row["pair"] == case.pair and row["opening"] == direct["opening"]
    prefix, deviations = True, []
    with world.opening(spec) as (game, state):
        for i, turn in enumerate(row["turns"]):
            assert turn["turn"] == i+1
            check_view(game, state, seat, turn)
            if turn["action"] is None:
                assert i+1 == len(row["turns"]) and not turn["effects"]
                game.record_parse_failure(state, seat, "logged parse failure")
                break
            for candidate in (turn["advice"], turn["revision"].get("alternative")):
                if candidate:
                    native(game, state, seat, candidate)
            if prefix:
                assert turn["advice"] == direct["moves"][i]
            if turn["advice"] and turn["advice"] != turn["action"]:
                item = dict(key=row["key"], game=case.game, arm=row["arm"], turn=i+1,
                            direct_prefix=prefix, shown=turn["revision"]["shown"],
                            matched=turn["revision"].get("alternative") == turn["action"])
                for name in ("action", "advice"):
                    item[name] = json.dumps(turn[name], sort_keys=True, separators=(",", ":"))
                effects = resolve(game, state, spec, row["turns"][:i], turn)
                deviations.append({**item, **effects})
            else:
                assert world.advance(game, state, seat, turn["action"]) == turn["effects"]
            prefix = prefix and turn["action"] == direct["moves"][i]
        assert game.is_terminal(state)
        score = game.score(state)
        assert score["primary_score"] == row["score"] and score["termination_reason"] == row["end"]
        assert score["parse_failed"] == row["parse_failed"]
    checksum = canonical([t["action"] for t in row["turns"]])
    if prefix and not row["parse_failed"]:
        assert direct["moves_sha256"] == checksum and row["score"] == direct["score"]
    return dict(key=row["key"], game=case.game, arm=row["arm"], turns=len(row["turns"]),
                score=row["score"], end=row["end"], overrides=len(deviations),
                same_as_direct=prefix and not row["parse_failed"], moves_sha256=checksum), deviations


def main():
    cases = panel()
    refs = references(cases)
    saved = records() if (HERE / "trajectories.json").exists() else {}

    def load(c, arm):
        return saved[key(c, arm)] if saved else read(finished(c, arm, RUN))

    tasks = []
    for c in cases:
        row = load(c, "adaptive")
        for arm in ARMS:
            if arm == "shadow" and not branch(row):
                continue
            tasks.append((c, load(c, arm), refs[c.pair, "p66"]))
    checks, gaps = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for check, deviations in pool.map(lambda args: verify(*args), tasks):
            checks.append(check)
            gaps.extend(deviations)
    save_table(HERE / "checks.csv", checks)
    if gaps:
        save_table(HERE / "deviations.csv", gaps)
    print("Replayed", len(checks), "episodes,", sum(c["turns"] for c in checks),
          "decisions,", len(gaps), "differences from the initial advisor")


if __name__ == "__main__":
    main()
