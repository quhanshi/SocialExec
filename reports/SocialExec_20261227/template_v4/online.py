"""Paired comparison with the original H controller and a single cumulative GalaxyWave ledger."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sys
import threading
import time

from .study import GW, MAIN, gateway, ledger, plan, require, dump, sha, galaxy, getpin
from .native import setup, play


def tasks(jobs, block):
    require(block in (1,2,3,4), "block must be 1..4")
    pairs = []
    for i,k in enumerate(sorted(jobs)[12*(block-1):12*block]):
        shift = i % len(MAIN)
        pairs.extend((k, arm) for arm in MAIN[shift:] + MAIN[:shift])
    require(len(pairs)==48, "wrong block size")
    return pairs


def manifest(info):
    return dict(**info, model=plan.MODEL, route=gateway.URL, effort="low",
                current=sha(Path(__file__).read_bytes()), order="cyclic, four methods on same case")


def run(live, block, workers):
    require(1<=workers<=12 and block in (1,2,3), "use blocks 1..3 for Galaxy")
    plan.check_images(benchmarks=("hanabi",))
    jobs, bundles, info = setup()
    batch = tasks(jobs,block)
    with (galaxy() if live else closing(ledger.open_db(GW,True))) as handle:
        db = handle.db if live else handle
        lock = handle.lock if live else threading.RLock()
        if live:
            ledger.pin(db,"online",manifest(info))
        else:
            require(dump(getpin(db,"online"))==dump(manifest(info)), "unexpected replay protocol")
        saved = dict(db.execute("SELECT scenario,payload FROM done"))
        if block>1 and live:
            require(all(a+"/"+k in saved for k,a in tasks(jobs,block-1)), "prior block incomplete")
        todo = [(k,m) for k,m in batch if m+"/"+k not in saved or not live]
        if not live:
            require(all(m+"/"+k in saved for k,m in todo), "incomplete block")
        print("block",block,"remaining",len(todo),"live",live,flush=True)

        def one(pair):
            k, arm = pair
            tag=arm+"/"+k
            def report(t,result):
                if live:
                    with lock:
                        db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                                   (tag,"hanabi",time.time(),t,"playing",result["version"]))
            def cached(*args):
                with lock:
                    return ledger.offline(db)(*args)
            if live and handle.stop:
                return
            try:
                record = play(jobs[k], arm, bundles[arm], handle.ask if live else cached, report)
                payload = dump(record)
                if live:
                    with lock:
                        db.execute("INSERT INTO done VALUES(?,?,?,?)",(tag,"hanabi",time.time(),payload))
                        db.execute("UPDATE progress SET status=? WHERE scenario=?",(record.get("failure","done"),tag))
                        print(tag,"score",record["score"],"reviews",sum(bool(t["attempts"]) for t in record.get("turns",[])),
                              "protected", round(handle.held/gateway.UNIT,4),flush=True)
                else:
                    require(payload==saved[tag],"replay mismatch "+tag)
            except BaseException:
                if live:
                    with lock:
                        handle.stop = handle.stop or "check "+tag
                        handle.lock.notify_all()
                raise

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one,todo))
        require(all(db.execute("SELECT 1 FROM done WHERE scenario=?",(m+"/"+k,)).fetchone() for k,m in batch),
                "incomplete block")
        print("saved" if live else "replayed",len(batch),flush=True)


if __name__ == "__main__":
    require(len(sys.argv)==4 and sys.argv[1] in ("live","replay"), "live/replay BLOCK WORKERS")
    run(sys.argv[1]=="live",int(sys.argv[2]),int(sys.argv[3]))
