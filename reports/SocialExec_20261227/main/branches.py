"""Offline score accounting with a fixed continuation. No model requests.

Start each simulation at the original seed and repeat the actually submitted moves up
through one decision. From that point on, use the same frozen program as the control.
A matching next action needs no simulation. The increments telescope exactly to the
observed score gap. They are path-dependent, not expected treatment effects.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json

from socialrsi.experiments.socialexec_main import batch, episode, native
from socialrsi.experiments.socialexec_main.policy import Policy
from .audit import ROOT, CASES, export, require, sha, dump


def common(before, after):
    """Identify the first decision at which two same-seed paths diverge."""
    for t, (a, b) in enumerate(zip(before["turns"], after["turns"]), 1):
        require(a["turn"] == b["turn"] == t and a["visible_sha"] == b["visible_sha"], "history drift")
        if a["move"] != b["move"]:
            return t
        require(a["feedback"] == b["feedback"] and a["actual"] == b["actual"], "environment drift")
    require(len(before["turns"]) == len(after["turns"]) and
            (before["score"], before["termination"]) == (after["score"], after["termination"]), "score drift")
    return None


class Prefix:
    def __init__(self, saved, policy, stop, move):
        self.saved, self.policy, self.stop, self.move = saved, policy, stop, move

    def close(self):
        pass

    def decide(self, obs, initial, policy, steps):
        t = len(steps)+1
        if t <= self.stop:
            row = self.saved["turns"][t-1]
            require(sha(dump(obs)) == row["visible_sha"], "branch input drift")
            return (row["move"] if t < self.stop else self.move), {}
        return self.policy.propose(initial, obs)["move"], {}

    def settle(self, step):
        if step["turn"] < self.stop:
            require(step["feedback"] == self.saved["turns"][step["turn"]-1]["feedback"], "branch feedback drift")


def decompose(saved, direct, branch):
    rows = []
    path = direct
    previous = 0
    while (t := common(path, saved)) is not None:
        require(t > previous, "branch not progressing")
        before = path["turns"][t-1]["move"]
        step = saved["turns"][t-1]
        after = step["move"]
        new = branch(t, after)
        rows.append(dict(turn=t, program_score=path["score"], submitted_score=new["score"],
                         delta=new["score"]-path["score"], before=dump(before), after=dump(after),
                         reason="+".join(step["reasons"]) or "delegated", paused=step["proposal"]["status"]=="disabled",
                         changed_version=step["version"] != saved["turns"][0]["version_before"],
                         conflict=bool(step["conflict"]), reviewed_change=step["draft"] != after))
        path, previous = new, t
    require(sum(r["delta"] for r in rows) == saved["score"] - direct["score"], "decomposition drift")
    return rows


def simulate(arm, key):
    def read(group):
        return json.loads((ROOT/"episodes"/group/(key+".json")).read_bytes())["record"]
    ref, saved, case = read("program"), read(arm), CASES[key]
    game = case["benchmark"]
    files = batch.selected(game)
    require(ref["initial"] == saved["initial"] == sha(dump(files)) and
            ref["pair"] == saved["pair"] == case["pair_key"] and
            ref["opening"] == saved["opening"] == case["opening_sha256"], "branch policy or opening mismatch")
    target = ROOT/"branches"/arm/(key+".json")
    fingerprint = sha(dump([saved, ref]))
    if target.exists():
        result = json.loads(target.read_bytes())
        require(result["signature"] == fingerprint, "stale branch")
        return result
    with Policy(game, files, after_move=native.AFTER_MOVE[game]) as policy:
        def branch(t, move):
            return episode.run(case, agent=Prefix(saved, policy, t, move))
        changes = decompose(saved, ref, branch)
        guards = []
        for step in saved["turns"]:
            if step["draft"] == step["move"]:
                continue
            require(step["conflict"], "change without check")
            t = step["turn"]
            draft = branch(t, step["draft"])
            submitted = branch(t, step["move"])
            guards.append(dict(turn=t, draft_score=draft["score"], submitted_score=submitted["score"],
                               delta=submitted["score"]-draft["score"], draft=dump(step["draft"]),
                               submitted=dump(step["move"])))
    result = dict(arm=arm, key=key, benchmark=game, signature=fingerprint,
                  changes=changes, guards=guards, delta=saved["score"]-ref["score"])
    native.save(target, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arms = ("main","full","intent","scope","recheck")
    parser.add_argument("--arms", nargs="+", choices=arms, default=arms)
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 5))
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()
    native.plan.check_images()
    jobs = [(a, f.stem) for a in args.arms for f in sorted((ROOT/"episodes"/a).glob("*.json"))]
    with ThreadPoolExecutor(args.workers) as pool:
        result = []
        for n, value in enumerate(pool.map(lambda job: simulate(*job), jobs), 1):
            result.append(value)
            if n % 10 == 0 or n == len(jobs):
                print("checked", n, len(jobs), flush=True)
    for arm in args.arms:
        for game in native.TASKS:
            data = [r for r in result if r["arm"] == arm and r["benchmark"] == game]
            if not data:
                continue
            for name in ("changes", "guards"):
                entries = [x for r in data for x in r[name]]
                print(arm, game, name, len(data), len(entries), sum(x["delta"] for x in entries),
                      Counter("win" if x["delta"]>0 else "loss" if x["delta"]<0 else "tie" for x in entries))
    if args.export:
        for name in ("changes", "guards"):
            export(name+".csv", [dict(arm=r["arm"], benchmark=r["benchmark"], key=r["key"], **x)
                                 for r in result for x in r[name]])


if __name__ == "__main__":
    main()
