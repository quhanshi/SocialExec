"""Replay a verified prior checked panel locally. Old replies are fixtures, never new decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_skill.checked import batch as parent
from . import runtime


def exercise(job, old, answers):
    def ask(s, t, i, messages, eligible):
        require(s == job.scenario, "wrong opening")
        return answers[t, i]

    new = runtime.episode(job, ask)
    require(new["pair"] == old["pair"] and new["opening"] == old["opening"]
            and new["score"] == old["score"], "trajectory changed")
    rows = []
    for a, b in zip(new["turns"], old["turns"], strict=True):
        for k in ("turn", "version", "backup", "active", "previous", "move", "auto", "program", "edit",
                  "reasons", "public_feedback", "observation_sha256"):
            require(a[k] == b[k], "changed " + k)
        require({k:v for k,v in a["settled"].items() if k != "followup"} == b["settled"],
                "changed public event")
        if not a["changed"] or a["edit"] != "install":
            continue
        report = next(r["replay"] for r in reversed(a["attempts"]) if "replay" in r)
        future = None
        for step in new["turns"][a["turn"]-1:a["turn"]+7]:
            if step["version"] != a["version"] or step["backup"] != a["backup"]:
                break
            future = step["settled"]["followup"]["all"]
        rows.append(dict(case=job.scenario, install=a["turn"], old=a["backup"][:16], new=a["version"][:16],
                         before=report["all"], recent=report["last8"], next8=future))
    return rows


def run(root):
    plan.check_images()
    proof = json.loads((root / "verified.json").read_bytes())
    jobs = {j.scenario: j for j in plan.jobs() if j.data.benchmark == "rhs"}
    tasks = []
    with closing(ledger.open_db(root, True)) as db:
        spec = parent.design_from_db(db)
        require(proof["design"] == sha(dump(spec)), "different prior protocol")
        for s, job in jobs.items():
            key = "V" + s
            saved = db.execute("SELECT payload FROM done WHERE scenario=?", (key,)).fetchone()
            if not saved:
                continue
            require(sha(saved[0]) == proof["rows"][key], "unverified prior row")
            old = json.loads(saved[0]).get("payload")
            if old and any(t["changed"] and t["edit"] == "install" for t in old["turns"]):
                answers = {(t,i): a for t,i,a in db.execute(
                    "SELECT turn,trial,answer FROM req WHERE scenario=? AND state='ok'", (key,))}
                tasks.append((job, old, answers))
    require(tasks, "no verified revisions")
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [r for group in pool.map(lambda args: exercise(*args), tasks) for r in group]
    return dict(phase="regression", model_calls=0, games=len(tasks), revisions=rows)
