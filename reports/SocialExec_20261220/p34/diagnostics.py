"""Post-hoc descriptions of V3 usage. Inspect traces only. Never run a model or archived program."""
from collections import defaultdict
import csv
import re

from reports.SocialExec_20261220.audit import csv_report
from .run import HERE, RUN, p, read, sha256_file, check


def main():
    verified = read(HERE/"verified.json")
    check(verified["manifest_sha256"]==sha256_file(RUN/"frozen_manifest.json"),"native verification")
    hashes = {x["key"]:x["trace_sha256"] for x in verified["runs"]}
    with (HERE/"turns.csv").open(encoding="utf8") as f:
        rows = {(r["case"],r["arm"],int(r["turn"])):r for r in csv.DictReader(f)}
    costs, programs, checks, cands = [],[],[],[]
    data = sorted(p.read_jsonl(RUN/"episodes.jsonl"),key=lambda x:(x["case"],x["arm_alias"]))
    for r in data:
        path = RUN/r["trace"]
        check(sha256_file(path)==hashes.pop(r["record_key"]),"changed trace")
        if r["arm_alias"]=="A":
            continue
        ts = read(path)["turns"]
        for t in ts:
            n = t["turn_idx"]
            w,base = [rows[r["case"],a,n] for a in ("SocialExecV3","A")]
            meta = dict(seed=w["seed"],opponent=w["opponent"],turn=n)
            a=t["audit"]
            events = a["bash_audit"]
            stage = ("initial_save" if int(w["saved"]) else
                     "automatic_plus_manual" if int(w["automatic"]) and int(w["manual"]) else
                     "automatic_only" if int(w["automatic"]) else "before_save")
            costs.append(dict(**meta,stage=stage,workspace=int(w["tokens"]),text=int(base["tokens"]),
                              manual=int(w["manual"]),calls=int(w["model_calls"]),net=int(w["payoff"]),
                              text_net=int(base["payoff"]),clipped=sum(bool(e.get("preview_clipped")) for e in events),
                              writes=sum("auto.py" in e["changed"] for e in events)))
            f = a.get("forecast") or {}
            if not f:
                continue
            file = t["files"]["auto.py"]
            code = file["text"]
            check(not file["clipped"] and file["sha256"]==f["version"],"version")
            y,x = int(w["target"]),int(w["choice"])
            for name,c in f["candidates"].items():
                cands.append(dict(**meta,name=name,fit_correct=c.get("fit_correct"),fit_total=c.get("fit_total"),
                                  value=c["value"],main=f["value"],action=x,target=y,
                                  hit=int(c["value"]==y) if c["value"] is not None else None))
            programs.append(dict(**meta,version=f["version"],primary=f["value"],action=x,target=y,
                      correct=int(y==f["value"]),aligned=int(x==f["value"]),review=int(a["review_due"]),
                      registered_names=" ".join(f["candidates"]),predict_sites=code.count("w.predict("),
                      differing_candidates=int(len({c["value"] for c in f["candidates"].values() if c["value"] is not None})>1)))
            # These probes were chosen by hand after seeing the scripts. They are not alternate rollouts.
            text = t["first"]["user"].split("Output STRICT JSON")[0]
            h = [(int(u),int(v)) for u,v in re.findall(r"Round \d+: you=(\d), opponent=(\d),",text)]
            check(len(h)==n-1,"past moves only")
            if (w["seed"],w["opponent"])==("s03","ToM2"):
                check("return h[-2]['opponent_choice']" in code and f["value"]==h[-2][1],"lag 2")
                name,value="lag3",h[-3][1]
            elif (w["seed"],w["opponent"])==("s04","ToM2"):
                check("w.predict(majority_recent" in code and code.count("w.predict(")==2 and
                      f["value"]==int(sum(v for _,v in h[-5:])>=3),"last registration")
                name,value="lag8",h[-8][1]
                check(any(f"period8b {value}" in e["stdout"] for e in events),"printed lag 8")
            elif (w["seed"],w["opponent"])==("s05","WSLS"):
                check("w.predict(last_opp" in code and f["value"]==h[-1][1],"repeat last")
                name,value="opposite_previous_self",1-h[-1][0]
            else:
                continue
            checks.append(dict(**meta,registered=f["value"],alternative=name,value=value,action=x,
                               target=y,original_hit=int(f["value"]==y),alternative_hit=int(value==y)))
    check(not hashes and len(costs)==24,"coverage")
    phases = defaultdict(list)
    for c in costs:
        phases[c["stage"]].append(c)
    groups = [dict(phase=name,n=len(items),**{k:sum(r[k] for r in items) for k in
            ("workspace","text","manual","calls","net","text_net","clipped","writes")}) for name,items in phases.items()]
    for fname,table in (("costs_by_turn",costs),("phases",groups),("registrations",programs),
                        ("candidates",cands),("checks",checks)):
        csv_report(HERE/f"{fname}.csv",table)
    print(len(costs),"workspace decisions",len(programs),"registrations",len(cands),"candidate observations")


if __name__=="__main__":
    main()
