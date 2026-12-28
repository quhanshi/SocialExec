"""Recover model-authored candidates and compute prefix-only shadow forecasts offline."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from csv import DictWriter
from pathlib import Path
import argparse
import json
from statistics import fmean

from socialrsi.experiments.socialexec_main import batch, budget, native
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.workspace.policy_file import PolicyFile, decode
from reports.SocialExec_20261227.main import fresh, judgment, revision_probe
from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.experiments.socialexec_study import rhs

ROOT = Path("runs/socialexec_shadow_20261228")
HERE = Path(__file__).resolve().parent
require, sha, dump = native.require, native.sha, native.dump


def export(name, rows):
    with (HERE/(name+".csv")).open("w",encoding="utf8",newline="") as f:
        w = DictWriter(f,fieldnames=dict.fromkeys(k for r in rows for k in r),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def load(path):
    return json.loads(path.read_bytes())


def cases():
    items = {k:v for k,v in revision_probe.panel().items() if v[0]["benchmark"]=="rhs"}
    require(len(items)==47, "wrong handoff panel")
    return items


def candidate(key, record, index):
    """Match a successful exact edit against the original receipt and the archived digest."""
    old = load(budget.ROOT/"preview"/(key+".json"))
    require(old["opening"]==record["opening"] and old["turn"]==index+1 and
            old["original_prompt"]==record["turns"][index]["attempts"][0]["prompt"],"wrong edit origin")
    with closing(ledger.open_db(budget.ROOT/"galaxy",True)) as db:
        for i,call in enumerate(old["attempts"]):
            if call.get("tool") not in ("Edit","Write") or call.get("failed"):
                continue
            raw = db.execute("SELECT answer FROM req WHERE scenario=? AND turn=? AND state='ok'",
                             (f"preview/{key}/r{i}",index+1)).fetchone()[0]
            require(sha(raw)==call["reply"],"reply mismatch")
            edit = decode(raw)
            edit.pop("preview",None)
            file = PolicyFile(batch.selected("rhs")["rules.py"],limit=24000)
            file.apply(edit)
            if sha(file.source)==old["candidate"]:
                return file.source,edit,old
    raise RuntimeError("no matching pre-outcome candidate")


def prepare():
    paths,_ = judgment.dataset()
    tag,files = fresh.fresh("rhs")
    require(tag=="C","alternate drift")
    primary = load(judgment.ROOT/"predictions.json")
    require(primary["initial"]==sha(dump(batch.selected("rhs"))),"active policy drift")
    memo = {}
    with Policy("rhs",files,after_move=False) as alt:
        alt.selftest()
        for pair in paths.values():
            for path in pair:
                role, public = path["role"], []
                initial = judgment.observation(role,[])["state"]
                for k in range(max(rhs.CHECKS)+1):
                    sig = sha(dump([role,public]))
                    if sig not in memo:
                        obs = judgment.observation(role,public)
                        p = alt.propose(initial,obs)["p"]
                        require(native.decision.probability(p),"invalid alternate")
                        memo[sig] = p
                    public.append([path["focal"][k],path["other"][k]])
    require(memo.keys()==primary["memo"].keys(),"prefix mismatch")
    native.save(ROOT/"alternative.json",dict(initial=sha(dump(files)),memo=memo))
    print("forecast prefixes",len(memo),flush=True)


def replay(item):
    key,(case,rec,index) = item
    src,_,old = candidate(key,rec,index)
    files = batch.selected("rhs")
    frames = revision_probe.observations(case,rec)
    initial = frames[0]["state"]
    trace = []
    with Policy("rhs",files,after_move=False) as active, Policy("rhs",{**files,"rules.py":src},after_move=False) as alt:
        alt.selftest()
        for obs,step in zip(frames[index+1:],rec["turns"][index+1:],strict=True):
            a,b = [p.propose(initial,obs) for p in (active,alt)]
            y = step["actual"]
            require(y in (0,1),"unknown event")
            trace.append(dict(turn=step["turn"],active=a["p"],candidate=b["p"],y=y,
                              changed=a["move"]!=b["move"]))
    for name,field in (("active","current_brier"),("candidate","other_brier")):
        err = fmean((r[name]-r["y"])**2 for r in trace)
        require(abs(err-old["later"][field])<.00000051,"archived comparison drift")
    require(sum(x["changed"] for x in trace)==old["later"]["disagreements"],"action drift")
    native.save(ROOT/"follow"/(key+".json"),dict(key=key,trace=trace,
        opening=rec["opening"],candidate=old["candidate"],installed=old["adopted"]))


def summary():
    rows = []
    for key in cases():
        data = load(ROOT/"follow"/(key+".json"))
        trace = data["trace"]
        delta = [(r["candidate"]-r["y"])**2-(r["active"]-r["y"])**2 for r in trace]
        rows.append(dict(key=key,opening=data["opening"],installed=data["installed"],
                         n=len(trace),changed=sum(r["changed"] for r in trace),
                         forecasts_changed=sum(round(r["candidate"],8)!=round(r["active"],8) for r in trace),
                         reversed_direction=sum((r["candidate"]-.5)*(r["active"]-.5)<0 for r in trace),
                         first8=fmean(delta[:8]),later=fmean(delta[8:]),whole=fmean(delta)))
    export("candidate_windows",rows)
    print("copies",len(rows),sum(r["n"] for r in rows),sum(r["changed"] for r in rows))
    stats = []
    for group,pred in (("all",lambda r:True),("early_gain",lambda r:r["first8"]<0),
                       ("other",lambda r:r["first8"]>=0),("installed",lambda r:r["installed"])):
        subset = [r for r in rows if pred(r)]
        if not subset:
            continue
        s = clustered([(r["opening"],r["later"]) for r in subset])
        a,b = s["bootstrap95"] or [None,None]
        stats.append(dict(group=group,n=len(subset),openings=s["openings"],later_delta=s["mean"],
                          low=a,high=b,better=sum(r["later"]<0 for r in subset),
                          worse=sum(r["later"]>0 for r in subset)))
        print(stats[-1])
    export("candidate_effects",stats)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("task",choices=("prepare","replay","score"))
    task = p.parse_args().task
    if task=="prepare":
        prepare()
    else:
        if task=="replay":
            with ThreadPoolExecutor(3) as pool:
                for i,_ in enumerate(pool.map(replay,cases().items()),1):
                    if i%5==0: print("verified",i,flush=True)
        summary()
