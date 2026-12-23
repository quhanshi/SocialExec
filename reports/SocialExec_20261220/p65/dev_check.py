"""Post-hoc regression check on the same development conditions, after all screen scores were locked."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from statistics import fmean

from .design import HERE, ROOT, read, save_snapshot, sha256_file
from .diagnose import load_case, replay
from .evaluate import sample, signature
from .schedule import tasks
from .seal import ARMS
from .summarize import write_csv
from .verify import image_id


def verify_one(t,arm,frozen):
    name, = [name for name,v in frozen["versions"].items()
             if v["arm"]==arm and name.startswith(t["benchmark"]+"-")]
    result=sample(t,name,frozen["image"],frozen["runner"])
    result=json.loads(json.dumps(result))
    assert result==load_case(t,arm,frozen)
    if arm!="initial":
        replay(t,result)
    return result


def main():
    frozen=read(HERE/"sealed.json")
    assert signature()==frozen["runner"] and image_id()==frozen["image"]
    assert all(sha256_file(ROOT/f)==v for f,v in frozen["inputs"].items())
    completed=read(HERE/"replay.json")["rows"]
    assert sum(r["split"]=="screen" for r in completed)==112
    bindings=dict(post_hoc=True,script=sha256_file(HERE/"dev_check.py"),seal=sha256_file(HERE/"sealed.json"),
                  scores=sha256_file(HERE/"scores.csv"),replay=sha256_file(HERE/"replay.json"),
                  comparison="same 20 dev cases, initial vs review vs feedback, no selection or further revision")
    path=HERE/"dev_check_plan.json"
    if path.exists() and read(path)!=bindings:
        raise ValueError("Inputs changed after the diagnostic was planned")
    save_snapshot(path,bindings)
    rows=[]
    observations=[]
    costs=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for g,conditions in tasks()["offline_dev"].items():
            jobs={t["pair_key"]:{arm:pool.submit(verify_one,t,arm,frozen) for arm in ARMS} for t in conditions}
            for t in conditions:
                group={a:f.result() for a,f in jobs[t["pair_key"]].items()}
                assert len({r["details"][0]["view_sha256"] for r in group.values()})==1
                rows.append(dict(game=g,pair=t["pair_key"],item=t["item_id"],seat=t["evaluated_seat"],
                                 other=t["other_roles"],**{a:r["score"] for a,r in group.items()}))
                for arm,r in group.items():
                    if arm=="initial":
                        continue
                    trail=r["details"]
                    costs.append(dict(game=g,arm=arm,pair=t["pair_key"],score=r["score"],end=r["status"],
                        decisions=len(trail),guest_s=sum(d["elapsed_s"] for d in trail),elapsed_s=r["elapsed_s"]))
                    observations.append(dict(pair=t["pair_key"],arm=arm,moves=[d["report"]["move"] for d in trail]))
            print(g,{a:fmean(r[a] for r in rows if r["game"]==g) for a in ARMS},flush=True)
    write_csv("dev_check.csv",rows)
    save_snapshot(HERE/"dev_check.json",dict(timings=costs,actions=observations))


if __name__=="__main__":
    main()
