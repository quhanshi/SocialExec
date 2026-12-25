"""Launch, monitor, pause, resume, and replay a single development panel."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import time
import traceback

from . import archive
from .ledger import Meter, Halt, exclusive, open_db, log, status, offline
from .plan import WORKERS, jobs, check_images, dump, fingerprint, require, sha
from .rollout import episode


def base_row(root, job):
    row = json.loads((root/"base"/(job.scenario+".json")).read_text("utf-8"))
    require(row["arm"]=="base" and row["opening"] == job.data.opening_sha256 and
            row["pair"] == job.data.pair_key and row["scenario"] == job.scenario and
            all(t["program"] and not t["review"] for t in row["turns"]), "baseline binding")
    return row


def baseline(root):
    with exclusive(root):
        check_images()
        items = jobs()
        folder = root/"base"
        folder.mkdir(exist_ok=True)
        def one(j):
            path = folder/(j.scenario+".json")
            if not path.exists():
                require(not (root/"loop.sqlite3").exists(), "cannot generate a new baseline after launch")
                row = episode(j)
                temp = path.with_suffix(".part")
                temp.write_text(dump(row), encoding="utf8")
                temp.replace(path)
            return base_row(root,j)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for row in pool.map(one,items):
                log(phase="baseline",scenario=row["scenario"],score=row["score"])


def manifest(root, items):
    return {**fingerprint(items), "control":{j.scenario:sha(dump(base_row(root,j))) for j in items}}


def watch(root):
    with closing(open_db(root,True)) as db:
        log(**status(db))
        for x in db.execute("SELECT * FROM progress WHERE status!='done' ORDER BY scenario"):
            print(x["scenario"],x["game"],"turn",x["turn"],x["status"],"age_s",round(time.time()-x["t"]))


def live(root):
    with exclusive(root), closing(open_db(root)) as db:
        require(not (root/"CLOSED").exists() and not (root/"PAUSE").exists(),"run sealed or paused")
        check_images()
        items = jobs()
        runs = set(r[0] for r in db.execute("SELECT scenario FROM done"))
        pending = [j for j in items if j.scenario not in runs]
        if not pending:
            log(phase="complete",**status(db))
            return
        meter = Meter(root, db, manifest(root,items))

        def one(j):
            key = j.scenario
            def record(t, phase, version=None):
                db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                           (key,j.data.benchmark,time.time(),t,phase,version))
            def progress(t, result):
                with meter.lock:
                    record(t,"acting",result["version"])
                    if meter.stop:
                        raise Halt(meter.stop)
            def ask(c,t,trial,messages):
                with meter.lock:
                    record(t,"model_"+str(trial))
                return meter.ask(c,t,trial,messages)
            with meter.lock:
                if meter.stop:
                    return
                record(0,"starting")
            try:
                row = episode(j,ask,progress)
                with meter.lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(key,row["game"],time.time(),dump(row)))
                    record(len(row["turns"]),"done")
                    log(phase="done",scenario=key,game=row["game"],score=row["score"],
                        requests=sum(len(t["attempts"]) for t in row["turns"]))
            except Halt:
                with meter.lock:
                    record(0,"paused")
                raise
            except Exception as exc:
                with meter.lock:
                    record(0,"failed")
                    log(phase="failure",scenario=key,exception=type(exc).__name__,
                        frames=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-5:]])
                raise

        failed = 0
        try:
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                fs = [pool.submit(one,j) for j in pending]
                for f in as_completed(fs):
                    if f.exception():
                        failed += 1
                        if failed >= 4 and not meter.stop:
                            with meter.lock:
                                meter.stop = "repeated errors"
                                meter.lock.notify_all()
        finally:
            meter.client.close()
            try:
                meter.refresh()
            except Exception:
                log(phase="wallet_pending")
            log(phase="finish",failed=failed,guard=meter.stop,**status(db))
        if failed or meter.stop or db.execute("SELECT count(*) FROM done").fetchone()[0] != len(items):
            raise Halt(meter.stop or "incomplete panel")


def replay(root):
    check_images()
    items = jobs()
    with closing(open_db(root,True)) as db:
        spec = json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
        recorded = dict(db.execute("SELECT scenario,payload FROM done"))
        legacy = spec.get("protocol") == "socialexec_loop_screen_01"
        if legacy:
            archive.verify(root, spec, "socialexec_loop_screen_01", recorded)
        else:
            require(dump(spec) == dump(manifest(root,items)), "manifest changed")
        require(set(recorded) == {j.scenario for j in items}, "incomplete panel")
    def verify(j):
        with archive.replay_indices(legacy), closing(open_db(root,True)) as db:
            control = episode(j)
            require(dump(control) == dump(base_row(root,j)), "control replay mismatch: "+j.scenario)
            read = offline(db)
            actual = episode(j, archive.replay_answers(db, read) if legacy else read)
            require(dump(actual) == recorded[j.scenario], "loop replay mismatch: "+j.scenario)
            return j.scenario
    with ThreadPoolExecutor(max_workers=6) as pool:
        matched = list(pool.map(verify,items))
    proof = dict(exact=matched, rows={s:sha(data) for s,data in recorded.items()})
    if not (root/"CLOSED").exists():
        (root/"replay.json").write_text(dump(proof),encoding="utf8")
    log(phase="exact_replay",pairs=len(matched),inference=0)


def seal(root):
    with exclusive(root), closing(open_db(root,True)) as db:
        proof = json.loads((root/"replay.json").read_bytes())
        rows = {s:sha(data) for s,data in db.execute("SELECT scenario,payload FROM done")}
        s = status(db)
        require(len(rows)==36 and proof["rows"]==rows and set(proof["exact"])==set(rows), "replay mismatch")
        require(set(s["states"]) <= {"ok","limit","denied"} and s["peak"]<=WORKERS and s["peak_guard"]<=5,
                "unresolved ledger")
        require(s["drop"] and Decimal(s["drop"])==Decimal(s["estimated"])<=5, "balance not settled")
        with (root/"CLOSED").open("x",encoding="utf8") as f:
            f.write(dump(s))
        log(phase="closed",**s)
