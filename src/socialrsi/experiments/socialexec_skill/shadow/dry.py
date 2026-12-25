"""Small local smoke test. Both arms start from the identical tested draft."""
import json

from socialrsi.experiments.socialexec_loop import gateway
from socialrsi.experiments.socialexec_loop.plan import dump, require
from socialrsi.experiments.socialexec_skill.checked.dry import GOOD
from socialrsi.experiments.socialexec_skill.history.batch import check_pair
from . import panel, runtime, verify


def scripted(owner, turn, trial, messages):
    u = json.loads(messages[1]["content"])
    if turn == 1:
        if trial == 0:
            return dump(dict(edit="test", code=GOOD))
        edit = "install" if owner.startswith("F") else "shadow"
        return dump(dict(edit=edit, tested=u["pytest"]["ticket"], move="run", auto=False))
    if "shadow" in u:
        require(u["shadow_rule"] == GOOD and u["shadow"]["all"]["turns"] == 1, "unexpected candidate")
        return dump(dict(edit="promote", move="run", auto=False))
    if turn == 3:
        return dump(dict(edit="back", move="run", auto=True))
    return dump(dict(move="run", auto=turn >= 3))


def pair(arms, job, opening):
    cache, rows = {}, []

    def request(owner, turn, trial, messages):
        key, body = (owner, turn, trial), gateway.wire(messages, trial)
        if key not in cache:
            cache[key] = body, scripted(owner, turn, trial, messages)
        require(cache[key][0] == body, "shared prefix drift")
        return cache[key][1]

    for arm in arms:
        rows.append(runtime.episode(job, request, arm=arm, leader=arms[0], opening=opening))
    check_pair(*rows)
    paths = {r["arm"]: r["payload"]["turns"] for r in rows}
    f, s = paths["F"], paths["S"]
    require(f[0]["edit"] == "install" and s[0]["edit"] == "shadow" and s[0]["version"] == "base",
            "draft acted early")
    if len(s) > 1:
        require(s[1]["edit"] == "promote" and s[1]["version"] == f[0]["version"], "wrong activation")
    if len(s) > 2:
        require(s[2]["edit"] == "back" and s[2]["version"] == "base", "rollback failed")
    require([t["move"] for t in s] == [t["move"] for t in f], "unchanged action policy moved differently")
    return rows


def run():
    verify.check_image()
    rows = [r for arms, job in panel.panel(1) for r in pair(arms, job, panel.opening)]
    return dict(model_calls=0, paths=len(rows), turns=sum(len(r["payload"]["turns"]) for r in rows),
                scores={r["arm"] + r["scenario"]: r["payload"]["score"] for r in rows})
