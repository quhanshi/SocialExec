"""Budgeted, resumable development panel. Model traffic only through the shared loop ledger."""
from contextlib import closing
import json
from pathlib import Path
from statistics import mean

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, sha
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.checked import runtime as checked
from socialrsi.experiments.socialexec_skill.history import batch as history_batch
from socialrsi.experiments.socialexec_skill.history import runtime as history
from socialrsi.experiments.socialexec_study import games

from . import panel, runtime, verify

NAME = "rhs_shadow_first_02"
budget = history_batch.budget


def manifest(seeds, mode, cap):
    require(type(cap) is int and ledger.RESERVE <= cap <= history_batch.MAX_USD * gateway.UNIT,
            "invalid shared cap")
    jobs = panel.panel(seeds, mode)
    task = jobs[0][1].data
    spec = plan.fingerprint([job for _, job in jobs])
    modules = (runtime, panel, verify, protocol, history, history_batch, checked, games)
    code = {m.__name__: sha(Path(m.__file__).read_bytes()) for m in modules}
    code["batch"] = sha(Path(__file__).read_bytes())
    guests = {a: {k: sha(v) for k, v in runtime.checkout(task, a).items()} for a in jobs[0][0]}
    spec.update(protocol=NAME, cap=cap, max_usd=cap / gateway.UNIT, mode=mode, seeds=seeds,
                order=[a + j.scenario for arms, j in jobs for a in arms],
                guides=[sha(m.GUIDE) for m in (protocol, checked, history)], inputs=code, guests=guests)
    return spec


def summary(db):
    """Report every opening, including ties without exposure and missing or failed paths."""
    spec = verify.read(db)
    require(spec["protocol"] in (NAME, "rhs-first-shadow-1225-v1"), "wrong study")
    arms = sorted({k[0] for k in spec["order"]})
    rows = {k: json.loads(v) for k, v in db.execute("SELECT scenario,payload FROM done")}
    require(set(rows) <= set(spec["order"]), "foreign result")
    results = {}
    for a in arms:
        paths = [r["payload"] for k, r in rows.items() if k[0] == a and "payload" in r]
        turns = [t for p in paths for t in p["turns"]]
        results[a] = dict(valid=len(paths), failed=sum(k[0] == a and "failed" in r for k, r in rows.items()),
                          mean_score=mean(p["score"] for p in paths) if paths else None,
                          direct=sum(t["edit"] == "install" and t["changed"] for t in turns),
                          tracked=sum(t["edit"] == "shadow" for t in turns),
                          promoted=sum(t["edit"] == "promote" for t in turns),
                          manual=sum(not t["program"] for t in turns))
    info = dict(ledger.status(db), expected=len(spec["order"]), finished=len(rows), arms=results)
    if len(arms) == 2:
        diff, exposed = [], 0
        for job in spec["jobs"]:
            f, s = (rows.get(a + job["condition"]) for a in arms)
            if not f or not s:
                continue
            history_batch.check_pair(f, s)
            if "payload" in f and "payload" in s:
                diff.append(s["payload"]["score"] - f["payload"]["score"])
                exposed += int(bool(s["fork"]))
        info["paired"] = dict(valid=len(diff), exposed=exposed, S_minus_F=mean(diff) if diff else None,
                              higher=sum(v > 0 for v in diff), tied=diff.count(0), lower=sum(v < 0 for v in diff))
    return info


def play(arm, leader, job, request, progress):
    return runtime.episode(job, request, arm=arm, leader=leader, opening=panel.opening, progress=progress)


def run(root, seeds, mode, cap):
    """Resume only the pinned design. Never enter a paid path for a completed panel."""
    spec = manifest(seeds, mode, cap)
    with ledger.exclusive(root):
        require(not (root / "CLOSED").exists() and not (root / "PAUSE").exists(), "closed or paused")
        with closing(ledger.open_db(root)) as db:
            ledger.pin(db, "design", spec)
            ledger.pin(db, "limits", [cap, ledger.RESERVE, "1.25"])
            done = {k for k, in db.execute("SELECT scenario FROM done")}
            require(done <= set(spec["order"]), "foreign rows")
            pending = [(arms, j) for arms, j in panel.panel(seeds, mode)
                       if any(a + j.scenario not in done for a in arms)]
            if not pending:
                return summary(db)
            verify.check_image()
            meter = ledger.Meter(root, db, spec, cap=cap)
            try:
                history_batch.execute(db, meter, pending, play=play)
            finally:
                meter.client.close()
                try:
                    meter.refresh()
                except Exception:
                    ledger.log(phase="balance_pending")
            return summary(db)
