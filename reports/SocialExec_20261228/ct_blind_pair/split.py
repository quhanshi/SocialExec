"""Post hoc split by the number of uncertain alternatives, never by actual outcome."""
import argparse
from statistics import fmean
from .score import HERE,BLIND,effect,export,native,require,read,SOURCES


def split(prefix):
    games=native.rows(HERE/(prefix+"games.csv"))
    panels={}
    methods=("separate",*BLIND)
    for tag in SOURCES:
        sample=[r for r in games if r["sample"]==tag]
        if not sample:
            continue
        packets=read(tag)
        for r in sample:
            for name in (*methods,"program","draft"):
                r[name]=float(r[name])
            count=0
            if r["uid"]:
                req=packets[r["key"]]["request"]
                count=sum(req[k]["failure_net"] is not None for k in ("program","draft"))
                require(count==int(r["events"]),"event coverage drift")
            r["applicable"]=count
            for name in BLIND:
                r[name+"_dual"]=r[name] if count==2 else r["separate"]
        panels[tag]=sample
    if "primary" in panels:
        for tag in ("value_primary","value_scope"):
            panels[tag+"_both"]=panels[tag]+panels[tag+"_repeat"]
    groups,contrasts=[],[]
    for tag,rows in panels.items():
        for n in (1,2):
            data=[r for r in rows if r["applicable"]==n]
            if not data:
                continue
            for name in methods:
                signed=[r[name]-r["program"] for r in data]
                groups.append(dict(sample=tag,uncertain=n,pairs=len(data),arm=name,
                            gain=sum(max(0,x) for x in signed),loss=sum(max(0,-x) for x in signed),
                            total_over_program=sum(signed),total_over_separate=sum(r[name]-r["separate"] for r in data),
                            event_brier=fmean(float(r[name+"_brier"]) for r in data)))
        for name in BLIND:
            contrasts.append(effect(tag,name+"_dual","separate",rows))
        print(tag, "only when both uncertain", [round(q["mean"],3) for q in contrasts[-3:]])
    export(prefix+"by_applicability",groups)
    export(prefix+"dual_effects",contrasts)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--prefix",choices=("main_results_","amd_main_results_","results_"),default="results_")
    split(cli.parse_args().prefix)
