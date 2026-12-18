"""Verify the additional one-sentence condition and compare it by original opening."""
from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import social_note as note
import confirm_note as confirm
from measure_social import read,write,check,checked_rows,OUT,TOKENS


def results(rows):
    totals, effects=[],[]
    fields = ["success","pass","focal_input_tokens","focal_output_tokens","focal_reasoning_tokens",
              "bash_calls","python_exec_calls","inputs4","inputs5"]
    for bench in ("hb","av","nc"):
        for scope in (("initial",) if bench=="nc" else ("initial","fresh","all")):
            group=[r for r in rows if r["bench"]==bench and (
                scope=="all" or (scope=="initial")==(r["wave"]==0))]
            if not group:
                continue
            for arm in "ACG":
                g=[r for r in group if r["arm"]==arm]
                counts={k:sum(r[k] for r in g) for k in fields}
                totals.append(dict(bench=bench,scope=scope,arm=arm,n=len(g),**counts,
                                   used=sum(r["bash_calls"]>0 for r in g),saved=sum(r["saved_script"] for r in g),
                                   errors=sum(r["nonzero"] for r in g)))
            for ref in "CA":
                for field in fields:
                    by_opening=defaultdict(lambda:defaultdict(list))
                    for r in group:
                        if r["arm"] in (ref,"G"):
                            by_opening[r["case"]][r["arm"]].append(r[field])
                    vals=[(sum(g[ref])/len(g[ref]),sum(g["G"])/len(g["G"])) for g in by_opening.values()]
                    n=len(vals)
                    d=[y-x for x,y in vals]
                    scale=100 if field in ("success","pass") else 1
                    rng=Random(121834)
                    dist=sorted(sum(rng.choices(d,k=n))*scale/n for _ in range(5000))
                    base=sum(x for x,y in vals)
                    effects.append(dict(bench=bench,scope=scope,ref=ref,metric=field,n=n,
                                        delta_mean=round(sum(d)*scale/n,3),
                                        lo=round(dist[124],3),hi=round(dist[4874],3),
                                        relative_pct=round(sum(d)*100/base,2) if base else ""))
    return totals,effects


def main():
    p=ArgumentParser()
    p.add_argument("--seeds",nargs="+",type=int,default=[0,1,2,3])
    p.add_argument("--confirm",action="store_true")
    args=p.parse_args()
    rows,extra=[],[]
    for seed in ([None] if args.confirm else args.seeds):
        folder=confirm.DIRECTORY if args.confirm else note.directory(seed)
        if args.confirm:
            tasks,pairs=confirm.design()
            px={}
        else:
            tasks,px,pairs=note.design(seed)
        spec=json.loads((folder/"frozen_manifest.json").read_bytes())
        wanted=confirm.manifest(tasks,pairs,spec["docker"]) if args.confirm else note.manifest(tasks,pairs,spec["docker"],seed)
        check(all(spec[k]==json.loads(json.dumps(v)) for k,v in wanted.items()),"Changed plan")
        g,unused=checked_rows(folder,tasks,px)
        hashes={r["record_key"]:r["opening_sha256"] for r in read(folder/"episodes.jsonl") if not r.get("error")}
        extra.extend(unused)
        check(len(g)==len(tasks),"Incomplete run")
        orig=confirm.follow.DIRECTORY if args.confirm else note.repeat.directory(seed) if seed else note.run.RUNS/"social_1214_v1"
        prior={r["record_key"]:r for r in read(orig/"episodes.jsonl") if not r.get("error")}
        for new in g:
            c=prior[new["record_key"]]
            a=prior[new["record_key"][:-1]+"A"]
            check(a["opening_sha256"]==c["opening_sha256"]==hashes[new["record_key"]] and
                  a["focus"]==c["focus"]==new["focus"],"Opening changed")
            for arm,r in zip("ACG",[a,c,new],strict=True):
                subset={k:r[k] for k in ("record_key","focus","bench","success","pass","bash_calls",
                    "python_exec_calls","saved_script","nonzero","fallback","model_calls",*TOKENS,
                    *("focal_"+k for k in TOKENS))}
                case=r[{"hb":"question","av":"opening_id","nc":"goal_id"}[r["bench"]]]
                rows.append(dict(wave=new["repeat"] if args.confirm else seed,case=case,arm=arm,**subset,**{
                    f"inputs{m}":r["focal_input_tokens"]+m*r["focal_output_tokens"] for m in (4,5)}))
        print("Verified",seed,len(g),flush=True)
    totals,effects=results(rows)
    OUT.mkdir(exist_ok=True,parents=True)
    name="confirm_notice" if args.confirm else "notice"
    write(OUT/(name+"_episodes.csv"),rows)
    write(OUT/(name+"_summary.csv"),[r for r in totals if not args.confirm or r["scope"]=="all"])
    write(OUT/(name+"_effects.csv"),[r for r in effects if not args.confirm or r["scope"]=="all"])
    if extra:
        write(OUT/(name+"_extra_attempts.csv"),extra)
    for a in totals:
        if a["scope"]=="all" or a["bench"]=="nc":
            print(*(a[k] for k in ("bench","arm","n","success","bash_calls","python_exec_calls",
                                   "focal_input_tokens","focal_output_tokens","inputs4")))


if __name__=="__main__":
    main()
