"""Live 2 x 2 pilot and read-only, exact native replay of all four cells."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import time

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require,dump,sha
from socialrsi.experiments.socialexec_study import qwen4_full
from .panel import panel, check, TEST, BLOCKS
from .draft import design, session, TARGET, HERE
from .screen import candidate, guest_id
from .arms import ARMS, play


def getpin(db,key):
    row=db.execute("SELECT v FROM pin WHERE k=?",(key,)).fetchone()
    require(row is not None,"missing "+key)
    return json.loads(row[0])


def protocol(db,jobs):
    require(dump(design())==dump(getpin(db,"design")),"design drift")
    selection=getpin(db,"screen")
    code=candidate(db,selection["winner"])
    require(sha(code)==selection["digest"],"wrong starter")
    require(all(guest_id(jobs[k].data,code)==selection["guest"] for k in TEST),"guest drift")
    scripts=("arms.py","run.py","screen.py","compact.py","truncated.py","guest.py")
    spec=dict(arms=ARMS,history=qwen4_full.history_hash(),screen=sha(dump(selection)),
              files={f:sha((HERE/f).read_bytes()) for f in scripts},
              p80=guest_id(jobs[TEST[0]].data,None))
    return code,spec


def pairs(ids):
    return [(arm,k) for k in ids for arm in ARMS]


def live(ids,workers):
    jobs=panel()
    plan.check_images(benchmarks=("hanabi",))
    with session() as m:
        db=m.db
        code,spec=protocol(db,jobs)
        ledger.pin(db,"play",spec)
        saved={row[0] for row in db.execute("SELECT scenario FROM done")}
        if ids==BLOCKS[1]:
            require(all(arm+"/"+k in saved for arm,k in pairs(BLOCKS[0])), "complete block 1 first")

        def one(pair):
            arm,k=pair
            key=arm+"/"+k
            if key in saved or m.stop: return
            def mark(t,result):
                with m.lock:
                    db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                               (key,"hanabi",time.time(),t,"playing",result["version"]))
            try:
                record=play(jobs[k],arm,code,m.ask,mark)
                with m.lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(key,"hanabi",time.time(),dump(record)))
                    db.execute("UPDATE progress SET status=? WHERE scenario=?",
                               (record.get("failure","done"), key))
                    ledger.log(saved=key,score=record["score"],turns=len(record.get("turns",[])),
                               **ledger.status(db))
            except Exception as exc:
                with m.lock:
                    m.stop=m.stop or type(exc).__name__+" "+key
                    m.lock.notify_all()
                raise

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one,pairs(ids)))


def verify(ids,workers):
    jobs=panel()
    with closing(ledger.open_db(TARGET,True)) as db:
        code,spec=protocol(db,jobs)
        require(dump(spec)==dump(getpin(db,"play")),"changed protocol")
        originals=check(jobs,min(workers,6))
        saved=dict(db.execute("SELECT scenario,payload FROM done"))
        def one(pair):
            arm,k=pair
            key=arm+"/"+k
            with closing(ledger.open_db(TARGET,True)) as replay:
                result=play(jobs[k],arm,code,ledger.offline(replay))
                require(dump(result)==saved[key],"replay mismatch "+key)
                return sha(saved[key])
        with ThreadPoolExecutor(max_workers=workers) as pool:
            receipts=list(pool.map(one,pairs(ids)))
        ledger.log(verified=len(ids)+len(receipts),new_requests=0,
                   digest=sha(dump([[originals[k] for k in ids],receipts])))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=("live","verify"))
    cli.add_argument("block",choices=("1","2","all"))
    cli.add_argument("--workers",type=int,default=8,choices=range(1,17))
    a=cli.parse_args()
    if a.action=="live":
        require(a.block!="all","start one balanced block at a time")
    ids=TEST if a.block=="all" else BLOCKS[int(a.block)-1]
    (live if a.action=="live" else verify)(ids,a.workers)
