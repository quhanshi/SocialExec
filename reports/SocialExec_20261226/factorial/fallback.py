"""Post-hoc diagnostic only. This hand-written Hanabi fallback never enters the four live arms."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from statistics import mean
from socialrsi.experiments.socialexec_loop import ledger,plan
from socialrsi.experiments.socialexec_loop.plan import dump,sha,require
from .direct import play_direct
from .draft import TARGET
from .run import panel,protocol,getpin
from .panel import TEST, SCREEN


def fallback_turn(t):
    return (t["first"] and t["info"]==8 and not t["safe"] and t["move"]["action_type"]=="PLAY")


def pure():
    records={}
    with closing(ledger.open_db(TARGET,True)) as db:
        digest=getpin(db,"screen")["digest"]
    for name in ("pure.json","pure_other.json"):
        d=json.loads((TARGET/name).read_text(encoding="utf8"))
        require(d["program"]==digest and not records.keys() & d["records"].keys(),"inconsistent pure guests")
        records.update(d["records"])
    return records


def guarded_source(code):
    old="        return rows[0]['action']\n"
    new=("        for row in rows:\n"
         "            if row['action']['action_type'] in ('REVEAL_RANK','REVEAL_COLOR'):\n"
         "                return row['action']\n"+old)
    require(code.count(old)==1,"expected one fallback")
    return code.replace(old,new)


def experiment():
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    with closing(ledger.open_db(TARGET,True)) as db:
        code,spec=protocol(db,jobs)
        require(dump(spec)==dump(getpin(db,"play")),"wrong program")
    modified=guarded_source(code)
    before=pure()
    ids=sorted(set(jobs)-set(SCREEN))
    require(len(ids)==42 and len(before)==2*len(ids),"wrong denominator")

    def one(k):
        ref=before["Starter/"+k]
        alt=play_direct(jobs[k],modified)
        triggers=[t["t"] for t in ref["rows"] if fallback_turn(t)]
        if not triggers:
            require(ref==alt,"changed untouched game "+k)
        else:
            i=triggers[0]-1
            require(ref["rows"][:i]==alt["rows"][:i]
                    and ref["rows"][i]["observation"]==alt["rows"][i]["observation"]
                    and alt["rows"][i]["move"]["action_type"].startswith("REVEAL_"),
                    "unmatched first divergence "+k)
        return k,alt

    with ThreadPoolExecutor(max_workers=3) as pool:
        results=dict(pool.map(one,ids))
    out=dump(dict(original=sha(code),modified=sha(modified),records=results))
    dest=TARGET/"fallback.json"
    if dest.exists():
        require(dest.read_text(encoding="utf8")==out,"different result")
    else: dest.write_text(out,encoding="utf8")
    for label,keys in [("main",TEST),("other",sorted(set(ids)-set(TEST))),("combined",ids)]:
        old_scores=[before["Starter/"+k]["score"] for k in keys]
        new_scores=[results[k]["score"] for k in keys]
        print(label,len(keys),mean(old_scores),mean(new_scores),
              "life_exhausted",sum(results[k]["auxiliary"]["life_exhausted"] for k in keys))
    print("digest",sha(out))


if __name__=="__main__":
    experiment()
