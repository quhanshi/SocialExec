"""Recompute the Hanabi report. No inference client, no hidden state."""
from pathlib import Path
from collections import defaultdict, Counter
from statistics import mean,median
import argparse
import csv
import json
from socialrsi.experiments.socialexec_loop.plan import dump,sha,require
from socialrsi.experiments.socialexec_loop_hanabi.verify import check_history,metrics,follow
from socialrsi.experiments.socialexec_loop_hanabi.__main__ import fingerprint

NAMES = {
    "history":"原 12 局中的程序出手",
    "previous":"原开局，始终授权",
    "other_seats":"同牌组，换搭档或席位",
    "other_decks":"另 4 副牌，常规搭档",
    "stress":"另 4 副牌，压力搭档",
    "fresh_regular":"新种子，常规搭档",
    "fresh_stress":"新种子，压力搭档",
}


def write_csv(path,rows):
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        for row in rows:
            w.writerow({k:dump(v) if isinstance(v,(list,dict)) else v for k,v in row.items()})


def build(root,out):
    native=root/"release"
    config=json.loads((native/"manifest.json").read_bytes())
    require(config["source"]==fingerprint(),"wrong code version")
    require(sum(len(z) for z in config["jobs"].values())==120,"wrong panel")
    sets=defaultdict(list)
    seeds=defaultdict(lambda:defaultdict(list))
    paired=[]
    hashes={}
    for p in sorted(native.glob("*.json")):
        if p.name=="manifest.json":
            continue
        require(p.read_bytes()==(root/"confirm"/p.name).read_bytes(),"replay mismatch")
        hashes[p.name]=sha(p.read_bytes())
        row=json.loads(p.read_bytes())
        s=row["case"]
        if s.startswith("D"):
            group="other_seats" if int(s[1:])>=49 else "previous"
        else:
            regular=row["partner"] in ("iggi","conservative_safe")
            if s.startswith("F"):
                group="fresh_regular" if regular else "fresh_stress"
                require(row["repeat"] in (40,41) and row["environment_seed"]>90000,"repeat mismatch")
            else:
                group="other_decks" if regular else "stress"
        steps=row["steps"]
        require(all(t["case"]==s for t in steps),"identity")
        sets[group].extend(steps)
        seeds[group][row["environment_seed"]].extend(steps)
        paired.append(dict(group=group,case=s,deck=row["deck"],seat=row["seat"],partner=row["partner"],
                            repeat=row["repeat"],seed=row["environment_seed"],control_score=row["score"],
                            turns=len(steps),old_handoffs=len(follow(steps,"p_old")),
                            new_handoffs=len(follow(steps,"p_new"))))
    require(len(hashes)==120,"incomplete replay")
    for path in sorted((root/"past").glob("*.json")):
        rows=check_history(json.loads(path.read_bytes()),historical=True)
        sets["history"].extend(dict(case=path.stem,**r) for r in rows)
    require(len(sets["history"])==433,"old replay incomplete")
    summary={}
    by_seed=[]
    step_table=[]
    for k,label in NAMES.items():
        a=metrics(sets[k],k=="history")
        a["games"]=len(set(t["case"] for t in sets[k]))
        a["label"]=label
        a["always_no_errors"]=a["common_plays"]
        summary[k]=a
        step_table.extend(dict(group=k,**r) for r in sets[k])
        if k=="history":
            continue
        for seed,data in sorted(seeds[k].items()):
            stat=metrics(data,False)
            by_seed.append(dict(group=k,seed=seed,games=len(set(t["case"] for t in data)),
                                n=stat["n"],old=stat["old"]["brier"],new=stat["new"]["brier"]))
        a["seed_count"]=len(seeds[k])
        a["seed_wins"]=sum(r["new"]<r["old"] for r in by_seed if r["group"]==k)
    for k in ("fresh_regular","fresh_stress"):
        require(summary[k]["seed_count"]==8 and summary[k]["games"]==32,"missing fresh seed")
    require(set(seeds["fresh_regular"])==set(seeds["fresh_stress"]),"not paired by seed")
    require(not set(seeds["fresh_regular"]).intersection(
        set().union(*(seeds[k] for k in ("previous","other_seats","other_decks","stress")))), "seed reuse")
    choices={(r["case"],r["turn"]):r for r in sets["history"] if not r["automatic"] and
             r["move"]!=r["before"] and r["move"]["action_type"]=="PLAY"}
    comparisons=[]
    for f in sorted((root/"verified_branches").glob("*.json")):
        require(f.read_bytes()==(root/"branches"/f.name).read_bytes(),"branch changed")
        x=json.loads(f.read_bytes())
        a,b=x["actual"],x["frozen"]
        t=choices.pop((x["case"],x["turn"]))
        require(a["move"]==t["move"] and b["move"]==t["before"], "action pair mismatch")
        require(a["state_sha"]==b["state_sha"] and (a["warning"] is not None)==t["blocked"]==a["acknowledged"],
                "invalid fork or warning")
        require(a["misfire"]==t["misfire"] and a["p"]==t["our_play_chance"],"forecast mismatch")
        comparisons.append(dict(case=x["case"],turn=x["turn"],offered=t["before"],played=t["move"],
                                nonplay=t["before"]["action_type"]!="PLAY",blocked=t["blocked"],
                                success_chance=t["our_play_chance"],misfire=t["misfire"],
                                play_then_program=a["score"],program=b["score"],delta=x["delta"],
                                state_sha=a["state_sha"]))
    require(len(comparisons)==18 and not choices, "missing fork")
    grouped={}
    for flag in (True,False):
        cells=[r for r in comparisons if r["blocked"] is flag]
        ds=[r["delta"] for r in cells]
        grouped["impossible" if flag else "uncertain_or_safe"]=dict(
            n=len(cells),cases=len({r["case"] for r in cells}),misfires=sum(r["misfire"] for r in cells),
            mean=mean(ds),median=median(ds),better=sum(x>0 for x in ds),same=ds.count(0),
            worse=sum(x<0 for x in ds),excluding_d06=mean(r["delta"] for r in cells if r["case"]!="D06"))
    require(sum(r["nonplay"] for r in comparisons)==16 and sum(r["nonplay"] and r["misfire"]
        for r in comparisons)==9 and sum(r["nonplay"] and r["blocked"] for r in comparisons)==8, "old denominator")
    out.mkdir(exist_ok=True,parents=True)
    write_csv(out/"actions.csv",step_table)
    write_csv(out/"games.csv",paired)
    write_csv(out/"branches.csv",comparisons)
    write_csv(out/"seeds.csv",by_seed)
    (out/"summary.json").write_text(json.dumps(dict(groups=summary,branches=grouped,model_calls=0,
        replay_count=len(hashes),source=config["source"]),ensure_ascii=False,indent=2),encoding="utf-8")
    (out/"replay_sha256.json").write_text(dump(hashes),encoding="utf-8")
    print("matched",len(hashes),len(step_table),len(comparisons))
    for k,r in summary.items():
        print(k,r["common"],r["old"]["common_errors"],r["new"]["common_errors"],r["n"],
              r["old"]["brier"],r["new"]["brier"])
    print(grouped)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("data",type=Path)
    args=parser.parse_args()
    build(args.root,args.data)
