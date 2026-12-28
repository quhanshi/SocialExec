"""Read-only HLE replay. Count discards only after the action disclosed the identity."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import csv
import json
import sqlite3
import sys

from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from socialrsi.experiments.socialexec_study.journal import unpacked
from reports.SocialExec_20261226.factorial.hints import diagnostic
from .study import AMD, GW, HERE, ROOT, dump, ledger, plan, run, sha, require, opening
from .native import setup
from .online import tasks


def save(name, rows):
    with (HERE / (name+".csv")).open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def amd_db(block):
    return sqlite3.connect((AMD/f"native{block}"/"study.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)


def replay_amd(jobs, bundles, info):
    """Check all completed records, including the two superseded results. No writes to the pause flag."""
    from .native import play
    from .finish import AMD_IDS, MAIN
    from .radeon_run import digest
    with closing(amd_db(4)) as db:
        meta={k:json.loads(v) for k,v in db.execute("SELECT name,value FROM meta")}
        require(meta["pause"] and dump(meta["manifest"]["study"])==dump(info),"AMD settings changed")
        require(not db.execute("SELECT 1 FROM attempts WHERE state='pending'").fetchone(),"in flight")
        saved={tag:unpacked(v) for tag,v in db.execute("SELECT job,data FROM results")}
        cache={(tag,s):(stamp,m,p) for tag,s,stamp,m,p in db.execute(
            "SELECT job,step,stamp,prompt,parsed FROM attempts WHERE state='ok'")}
    main={a+"/"+k for k in AMD_IDS for a in MAIN}
    require(set(saved)==main|{"free/V047","v4/V047"},"unexpected AMD coverage")
    def one(tag):
        a,k=tag.split("/")
        consumed=set()
        def answer(name,turn,trial,messages):
            key=(name,f"turn/{turn}/{trial+1}")
            stamp,prompt,parsed=cache[key]
            require(tag==name and stamp==digest(messages) and dump(unpacked(prompt))==dump(messages),
                    "changed AMD request")
            consumed.add(key)
            return unpacked(parsed)["text"]
        r=play(jobs[k],a,bundles[a],answer)
        require(dump(r)==dump(saved[tag]) and consumed=={x for x in cache if x[0]==tag},"AMD replay "+tag)
        return replay(jobs[k],a,r,False)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(one,sorted(saved)))
    columns=next(r for r in rows if r["score"] is not None)
    for group,selected in (("amd4",True),("superseded",False)):
        keep=[r for r in rows if (r["id"] in AMD_IDS)==selected]
        save(group,[{k:r.get(k) for k in columns} for r in keep])
        print(group,"verified",sum(r["score"] is not None for r in keep),"of",len(keep),flush=True)


def load(batch, jobs, bundles, info):
    if batch == "pure":
        require(dump(run.read(ROOT/"pure/manifest.json"))==dump(info), "changed pure inputs")
        return {(k,a):run.read(ROOT/f"pure/{k}_{a}.json") for k in jobs for a in bundles}
    block = int(batch[-1])
    pairs = sorted(tasks(jobs, block))
    if batch == f"galaxy{block}":
        source=GW
        if block==4:
            from .finish import FINAL, GW_IDS
            pairs=[p for p in pairs if p[0] in GW_IDS]
            source=FINAL
        with closing(ledger.open_db(source, True)) as db:
            data = {k:json.loads(p) for k,p in db.execute("SELECT scenario,payload FROM done")}
    else:
        require(batch==f"amd{block}", "unknown source")
        with closing(amd_db(block)) as db:
            data = {k:unpacked(p) for k,p in db.execute("SELECT job,data FROM results")}
    return {(k,a):data[a+"/"+k] for k,a in pairs}


def replay(job, arm, r, pure, opener=opening):
    prefix = dict(id=job.scenario, deck=job.spec["base_unit"], partner=job.spec["partner"],
                  seat=job.data.evaluated_seat, method=arm, score=r["score"], failure=r.get("failure",""),
                  failed_turn=r.get("turn"), moves_sha256=None)
    require(r["scenario"]==job.scenario, "job mismatch")
    if r["score"] is None:
        require(not pure and r["failure"]=="no_decision", "unexpected missing score")
        return prefix
    require(r["seat"]==prefix["seat"] and r["opening"]==job.spec["opening"]
            and r["pair"]==job.spec["pair_key"], "condition drift")
    seq = r["turns"]
    if pure:
        require(all(t["program"] and t["base"]["move"]==t["move"] for t in seq), "unexpected override")
    stats = dict(marked=0, playable=0, marked_playable=0, critical=0, obsolete=0)
    def discard(view, move, card):
        entry = view["own_card_knowledge"][move["card_index"]]
        known = entry["color"] is not None or entry["rank"] is not None
        ready = view["fireworks"][card["color"]]==card["rank"]
        stats["marked"] += known
        stats["playable"] += ready
        stats["marked_playable"] += known and ready
        stats["obsolete"] += view["fireworks"][card["color"]]>card["rank"]
        stats["critical"] += _is_critical_discard(card,view["fireworks"],view["discard_pile"])
    outcome = diagnostic(job,arm,r,discard=discard,opening=opener)
    row = {**prefix,**outcome,**stats}
    require(row["turns"]==len(seq), "wrong length")
    row.update(moves_sha256=sha(dump([t["move"] for t in seq])),
               lost=int(r["auxiliary"]["life_exhausted"]),
               program=sum(t["program"] for t in seq), overrides=sum(t["base"]["move"]!=t["move"] for t in seq),
               installs=sum(t["edit"]=="install" for t in seq),
               consultations=0 if pure else sum(t["review"] is not None for t in seq),
               calls=0 if pure else sum(len(t["attempts"]) for t in seq))
    return row


def audit(batch):
    plan.check_images(benchmarks=("hanabi",))
    jobs,bundles,info = setup()
    if batch=="amd4":
        return replay_amd(jobs,bundles,info)
    data = load(batch,jobs,bundles,info)
    def one(pair):
        k,a = pair
        return replay(jobs[k],a,data[pair],batch=="pure")
    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for row in pool.map(one,sorted(data)):
            rows.append(row)
            if len(rows)%48==0:
                print(batch,len(rows),"of",len(data),flush=True)
    # Keep the same schema even when the first scheduled game failed.
    columns = next(r for r in rows if r["score"] is not None)
    save(batch,[{k:r.get(k) for k in columns} for r in rows])
    print("Verified scores",sum(r["score"] is not None for r in rows),"of",len(rows),flush=True)


if __name__=="__main__":
    for source in sys.argv[1:]:
        audit(source)
