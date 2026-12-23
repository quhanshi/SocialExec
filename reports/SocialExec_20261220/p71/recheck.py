"""Rebuild the writer's past-only tests from native seat views and audit the subsequent rule uses."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json

from reports.SocialExec_20261220.p65.verify import start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p69.verify import check_view
from reports.SocialExec_20261220.p70 import design
from reports.SocialExec_20261220.p70.archive import records
from socialrsi.agents.socialexec.revisions import Frame, examples, probe
from socialrsi.agents.socialexec_checks.agent import CheckedRevisions
from socialrsi.agents.socialexec_checks.constraints import failure, play_status
from socialrsi.workspace.paths import digest

from .transfer import HERE


def frames(case, turns):
    ws = workspace(case.task.manifest_entry(), case.template, case.image)
    rows = []
    with world.opening(case.task.manifest_entry()) as (game, state):
        for t in turns:
            check_view(game, state, ws.seat, t)
            start(ws, game, state, t["turn"])
            moves = game.workspace_moves(state, ws.seat)
            if rows:
                rows[-1].reply = moves[len(rows[-1].moves):]
            assert t["context_hash"] == digest(ws._inputs["context.json"])
            rows.append(Frame(json.loads(ws._inputs["context.json"]), moves, t["advice"], t["evidence"], t["action"]))
            assert world.advance(game, state, ws.seat, t["action"]) == t["effects"]
        assert game.is_terminal(state)
    return rows, ws.backend


def audit(case, row):
    turns = row["turns"]
    if not any(t["revision"]["reviewed"] for t in turns):
        return []
    history, backend = frames(case, turns)
    records = []
    for t in turns:
        event = t["revision"]
        if not event["reviewed"]:
            continue
        n = t["turn"] - 1
        prior = history[:n]
        assert n >= 3 and sum(f.issue for f in prior[-6:]) >= 2
        assert [e["c"]["round"] for e in examples(prior)] == event["examples"]
        record = dict(item=case.task.item_id, seat=case.task.evaluated_seat, review=t["turn"],
                      status=event["status"], examples=",".join(map(str, event["examples"])),
                      rule=event.get("candidate_sha256"), tests=event.get("tested"),
                      replay_changes=event.get("historical_changes"))
        records.append(record)
        if event["status"] != "accepted":
            continue
        source = (HERE / "rules" / f"{case.task.item_id}_t{t['turn']:02d}.txt").read_bytes()
        assert digest(source) == event["candidate_sha256"]
        past = prior[-event["tested"]:]
        later = [i for i, x in enumerate(turns) if x["revision"].get("active_sha256") == digest(source)]
        assert all(i > n for i in later)
        batch = [*past, *(history[i] for i in later)]
        outputs = probe(backend, None, case.game, source, batch)
        changes = [(f, a) for f, a in zip(past, outputs[:len(past)]) if a and a != f.base]
        assert len(changes) == event["historical_changes"]
        future = []
        for i, action in zip(later, outputs[len(past):], strict=True):
            alt = action if action and action != history[i].base else None
            assert alt == turns[i]["revision"].get("alternative")
            if alt:
                future.append((history[i], alt))
        checker = CheckedRevisions(case.game, backend, None, mode="joint")
        checker.history = list(prior)
        result = {}
        checker.review(source.decode(), result)
        assert result["historical_changes"] == len(changes)
        assert bool(checker.source) == (not any(x["status"] == "impossible" for x in result["play_checks"]))
        record.update(checked_status=result["status"], eligible=result.get("eligible_changes", 0),
                      replay_impossible=sum(play_status(f.c, a) == "impossible" for f, a in changes),
                      replay_uncertain=sum(play_status(f.c, a) == "uncertain" for f, a in changes),
                      possible_pass=not any(failure(f.c, a) for f, a in changes),
                      all_certain=not any(failure(f.c, a, "certain") for f, a in changes),
                      joint_pass=not any(failure(f.c, a, "joint") for f, a in changes),
                      applied=len(later), new_changes=len(future), matched=sum(f.actual == a for f, a in future))
    return records


def main():
    saved = records()
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(audit, c, saved[design.key(c, "adaptive")]) for c in design.panel()]
        rows = [x for task in pending for x in task.result()]
    save_table(HERE / "recheck.csv", rows)
    for r in rows:
        print(r["item"], r["review"], r["status"], r.get("replay_impossible"),
              r.get("applied"), r.get("new_changes"))


if __name__ == "__main__":
    main()
