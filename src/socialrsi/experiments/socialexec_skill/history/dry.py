"""Identical scripted decisions across three native seat pairs, including two test attempts."""
import json
from concurrent.futures import ThreadPoolExecutor

from socialrsi.experiments.socialexec_loop import plan, gateway
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.checked.dry import GOOD, BAD
from . import batch


def scripted(key, t, trial, msgs):
    u = json.loads(msgs[1]["content"])
    if t == 1:
        require("replay" not in u and "followup" not in u, "premature evidence")
        return dump(dict(move="run", auto=False))
    if t == 2:
        if trial == 0:
            return dump(dict(edit="test", code=BAD[u["game"]]))
        report = u["pytest"]
        require(("replay" in u) == (key[0] == "H" and "ticket" in report), "wrong visibility")
        if "replay" in u:
            require(u["replay"]["all"]["turns"] == 1, "leaked pending observation")
        if trial == 1:
            return dump(dict(edit="test", code=GOOD))
        require(report["status"] == "pass", "second test failed")
        return dump(dict(edit="install", tested=report["ticket"], move="run", auto=False))
    require("replay" not in u and "pytest" not in u and u["followup"]["all"]["turns"] == t-2,
            "wrong forward window")
    return dump(dict(move="run", auto=True))


def pair(arms, job):
    cached, rows = {}, []

    def request(owner, t, i, messages):
        key = owner, t, i
        sig = sha(gateway.wire(messages, i))
        if key not in cached:
            cached[key] = sig, scripted(owner, t, i, messages)
        require(sig == cached[key][0], "non-identical shared request")
        return cached[key][1]

    for a in arms:
        rows.append(batch.exercise(a, arms[0], job, request))
    batch.check_pair(*rows)
    left, right = (r["payload"] for r in rows)
    for a, b in zip(left["turns"], right["turns"], strict=True):
        require({k:v for k,v in a.items() if k != "attempts"} ==
                {k:v for k,v in b.items() if k != "attempts"}, "test altered trajectory")
    require(left["score"] == right["score"], "score changed")
    if len(left["turns"]) >= 2:
        require(rows[0]["fork"] and rows[0]["fork"][0] == 2, "missing exposure")
    return job.data.benchmark, dict(turns=len(left["turns"]), fork=rows[0]["fork"], identical=True)


def run():
    plan.check_images()
    with ThreadPoolExecutor(max_workers=3) as pool:
        games = dict(pool.map(lambda p: pair(*p), batch.panel(1)))
    return dict(phase="dry", model_calls=0, games=games)
