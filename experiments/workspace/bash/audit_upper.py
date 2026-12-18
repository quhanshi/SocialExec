"""Offline audit of public inputs, completeness, observed costs and estimate sensitivity."""
import csv
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
from upper_play import directory, check, original, fb, run, TOKENS, fingerprint
from upper_games import OUT
from measure_social import write, input_files
import reference_ncp
import reference_avalon
import reference_hidden


def table(name):
    with (OUT/(name+".csv")).open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def verify_files():
    for bench in ("hb","av"):
        spec = json.loads((directory(bench)/"frozen_manifest.json").read_bytes())
        count = 0
        for task,path in original(bench):
            ctx = fb.reconstruct(task,json.loads(path.read_bytes()))
            if ctx is None:
                continue
            files = input_files(**ctx[1])
            public = json.loads(files["context.json"])
            if bench=="av":
                data = reference_avalon.analyze(public["evaluated_seat_id"], public["public_log"])
            else:
                rows = [json.loads(x) for x in files["events.jsonl"].splitlines()]
                data = reference_hidden.analyze(public["facts"],rows,public["seat"])
            check(fingerprint(data)==spec["contexts"][task.record_key]["table"],"Reference file mismatch")
            count+=1
        print("Rebuilt reference results from public files",bench,count)
    plans = json.loads((directory("nc")/"frozen_manifest.json").read_bytes())["contexts"]
    scores = []
    for t in run.design()[0]:
        if t.record_key not in plans:
            continue
        a = run.nc.NCPExploreToMAdapter()
        s = a.initialize(t.task,seed=t.repeat)
        prompt = a.messages(s,"controller")[1]["content"]
        plan = reference_ncp.plan(prompt)
        check(plan==plans[t.record_key]["plan"],"Plan mismatch")
        for step in plan+[dict(action="finish",args={})]:
            if a.is_terminal(s):
                break
            a.execute_action(s,a.parse_action(s,json.dumps(step)))
        score = a.score(s)
        final = s.offline_subgoal_history[-1]
        scores.append(dict(key=t.record_key,steps=len(plan),success=int(score["pass"]),native_failed=score["native_failed_calls"],
                           goals=len(final),achieved=sum(final)))
    check(len(scores)==34,"Missing plan")
    write(OUT/"ncp_plans.csv",sorted(scores,key=lambda r:r["key"]))


def comparison(panel,first,second):
    rows = table(panel)
    paired = {}
    for r in rows:
        def value(names,field):
            return sum(int(r.get(name+"_"+field,0)) for name in names.split())
        paired.setdefault(r["case"],[]).append([tuple(value(x,k) for k in TOKENS) for x in (first,second)])
    sums = {k:[[sum(p[a][j] for p in group) for j in range(3)] for a in range(2)]
            for k,group in paired.items()}
    out=dict(panel=panel,ref=first,arm=second,pairs=len(rows))
    for idx,side in enumerate(("a","b")):
        for j,k in enumerate(TOKENS):
            out[side+"_"+k]=sum(c[idx][j] for c in sums.values())
    for m in (4,5):
        scaled = [(a[0]+m*a[1],b[0]+m*b[1]) for a,b in sums.values()]
        def delta(g):
            return 100*(sum(y for x,y in g)/sum(x for x,y in g)-1)
        rng = Random(181257)
        dist = sorted(delta(rng.choices(scaled,k=len(scaled))) for _ in range(5000))
        out.update({f"ratio_{m}_pct":round(delta(scaled),2),
                    f"lo_{m}":round(dist[124],2),f"hi_{m}":round(dist[4874],2)})
    return out


def disclosure_groups():
    source = {r["question"]:r["source"] for r in table("../bash_social_1218/repeats") if r["bench"]=="hb"}
    initial = {(r["question"],r["seed"]):int(r["initial_correct"])+int(r["peers_correct"])
               for r in table("../bash_social_1218/hb_initial") if r["rounds"]=="2"}
    rows=table("exchange")
    check(len(initial)==len(rows)==212 and len(source)==53,"Original HiddenBench panel")
    summaries=[]
    for name in ("manual_or_adapted","generated","none_correct_initially","any_correct_initially"):
        if name in ("manual_or_adapted","generated"):
            group=[r for r in rows if source[r["case"]]==name]
        else:
            group=[r for r in rows if (initial[r["case"],r["seed"]]==0)==(name=="none_correct_initially")]
        summaries.append(dict(group=name,cases=len({r["case"] for r in group}),n=len(group),
                              **{k:sum(int(r[k]) for r in group) for k in ("natural","ask","quote","ledger")}))
    write(OUT/"exchange_groups.csv",summaries)


def main():
    verify_files()
    disclosure_groups()
    totals=[]
    bounds=[]
    for name in ("hb","av","exchange","live","nc","list"):
        progress=json.loads((directory(name)/"progress.json").read_bytes())
        costs=table(name+"_costs")
        sums={k:sum(int(r[k]) for r in costs) for k in ("requests",*TOKENS)}
        check(all(progress["usage"][k]==v for k,v in sums.items()),"Cost mismatch")
        totals.append(dict(panel=name,state=progress["state"],completed=progress["completed"],
                           total=progress["total"],**sums))
        if name in ("list","nc"):
            row=table(name+"_effects")[0]
            n=progress["total"]
            missing=n-int(row["n"])
            check(int(row["n"])==progress["completed"],"Pair count mismatch")
            if missing:
                check(len(table(name+"_missing"))==missing,"Missing schedule mismatch")
            net=int(row["treated"])-int(row["base"])
            bounds.append(dict(panel=name,ref=row["ref"],arm=row["arm"],planned=n,missing=missing,
                               observed_net=net,min_pp=round(100*(net-missing)/n,3),
                               max_pp=round(100*(net+missing)/n,3)))
    write(OUT/"accounting.csv",totals)
    write(OUT/"bounds.csv",bounds)
    costs=[comparison(p,"method","result") for p in ("hb","av","live","nc")]
    costs.append(comparison("av","plain","result"))
    costs.append(comparison("list","brief brief_peers","list list_peers"))
    write(OUT/"costs.csv",costs)
    for row in costs:
        print(*(row[k] for k in ("panel","ref","ratio_4_pct","lo_4","hi_4","ratio_5_pct")))
    print({k:sum(r[k] for r in totals) for k in ("requests",*TOKENS)})


if __name__=="__main__":
    main()
