"""Exact, read-only replay of saved responses. No provider client or wallet access."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import subprocess

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.history.batch import check_pair

from . import panel, runtime


def check_image():
    image_id = subprocess.check_output(
        ["docker", "image", "inspect", plan.IMAGE, "--format", "{{.Id}}"], timeout=20, text=True)
    require(image_id.strip() == "sha256:" + plan.IMAGES[plan.IMAGE], "policy image drift")


def read(db):
    row = db.execute("SELECT v FROM pin WHERE k='design'").fetchone()
    require(row, "missing design")
    return json.loads(row[0])


def replay(root, *, workers=4):
    """Never resume or rewrite old runs. Verify raw body bytes, scenario ownership and full outcomes."""
    require(type(workers) is int and 1 <= workers <= plan.WORKERS, "invalid worker count")
    with closing(ledger.open_db(root, True)) as db:
        db.execute("BEGIN")
        spec = read(db)
        if spec["protocol"] == "rhs-first-shadow-1225-v1":
            # Pre-integration pilot. Admit its exact design only on this read-only path.
            require(sha(dump(spec)) == "8d58895b65ad09b8c2120cd2ae4c8b7f5d4e69474880857f8e75e0920a035feb",
                    "unrecognized pilot")
            jobs = panel.panel()
        else:
            from .batch import manifest
            require(spec == manifest(spec["seeds"], spec["mode"], spec["cap"]), "design changed")
            jobs = panel.panel(spec["seeds"], spec["mode"])
        require(spec["jobs"] == [j.spec for _, j in jobs] and
                spec["order"] == [a + j.scenario for arms, j in jobs for a in arms], "wrong openings")
        saved = dict(db.execute("SELECT scenario,payload FROM done"))
        require(saved and set(saved) <= set(spec["order"]), "empty or foreign batch")
        cache = {}
        for s, t, i, sig, body, answer in db.execute(
            "SELECT scenario,turn,trial,sig,body,answer FROM req WHERE state='ok'"
        ):
            require((s, t, i) not in cache and sha(body) == sig and answer is not None, "bad cached response")
            cache[s, t, i] = (body, answer)

    def request(s, t, i, messages):
        key = s, t, i
        require(key in cache, f"missing response at {key}")
        body, answer = cache[key]
        require(gateway.wire(messages, i) == body, f"prompt drift at {key}")
        return answer

    def verify_pair(item):
        arms, job = item
        rows = []
        for arm in arms:
            key = arm + job.scenario
            if key not in saved:
                continue
            out = runtime.episode(job, request, arm=arm, leader=arms[0], opening=panel.opening)
            require(dump(out) == saved[key], "trajectory drift " + key)
            used = {(w["owner"], w["turn"], w["trial"]) for w in out["wire"] if w["owner"] == key}
            require(used == {k for k in cache if k[0] == key}, "unbound successful call " + key)
            rows.append(out)
        if len(rows) == 2:
            check_pair(*rows)
        return len(rows)

    check_image()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        n = sum(pool.map(verify_pair, jobs))
    require(n == len(saved), "unverified trajectories")
    return dict(verified=n, expected=len(spec["order"]), complete=n == len(spec["order"]),
                model_calls=0, design=sha(dump(spec)), rows=sha(dump({k: sha(v) for k, v in saved.items()})))
