"""Analyze matched HiddenBench discussions without pooling 2- and 15-round endpoints."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
import json
from pathlib import Path
from random import Random
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"src"))
import social_long as long
from measure_social import read,write,check,checked_rows,summarize,OUT,TOKENS


def estimate(rows,seeds):
    effects=[]
    for metric in ("success","pass","corrected","regressed","focal_input_tokens","focal_output_tokens",
                   "focal_reasoning_tokens","input_tokens","output_tokens","focal_units4","focal_units5"):
        groups=defaultdict(dict)
        for r in rows:
            for length in ("short","long"):
                groups[r["question"],r["seed"]][length,r["arm"]]=r[length+"_"+metric]
        check(len(groups)==53*len(seeds),"Missing paired episode")
        for contrast,keys in [
            ("long C-A",[("long","C",1),("long","A",-1)]),
            ("short C-A",[("short","C",1),("short","A",-1)]),
            ("A long-short",[("long","A",1),("short","A",-1)]),
            ("C long-short",[("long","C",1),("short","C",-1)]),
            ("interaction",[("long","C",1),("long","A",-1),("short","C",-1),("short","A",1)])]:
            diffs=defaultdict(list)
            for (q,seed),g in groups.items():
                diffs[q].append(sum(g[length,arm]*weight for length,arm,weight in keys))
            d=[sum(diffs[q])/len(seeds) for q in sorted(diffs)]
            rng=Random(20261218)
            factor=100 if metric in ("success","pass","corrected","regressed") else 1
            boots=sorted(sum(rng.choices(d,k=len(d)))*factor/len(d) for _ in range(5000))
            effects.append(dict(metric=metric,contrast=contrast,pairs=len(groups),n=len(d),
                                delta=round(sum(d)*factor/len(d),2),lo=round(boots[124],2),hi=round(boots[4874],2)))
    return effects


def main():
    parser=ArgumentParser()
    parser.add_argument("--seeds",type=int,nargs="+",default=[0,1,2,3])
    args=parser.parse_args()
    comparisons,all_rows,summary,other=[],[],[],[]
    phases=defaultdict(Counter)
    for seed in args.seeds:
        tasks,prefixes,pairs=long.design(seed)
        folder=long.directory(seed)
        spec=json.loads((folder/"frozen_manifest.json").read_bytes())
        expected=long.manifest(tasks,pairs,spec["docker"],seed)
        check(all(spec[k]==json.loads(json.dumps(v)) for k,v in expected.items()),"Long protocol mismatch")
        rows,extra=checked_rows(folder,tasks,prefixes)
        check(len(rows)==106,"Incomplete long panel")
        other.extend(extra)
        all_rows.extend(dict(wave=seed,**r) for r in rows)
        compact,_,_=summarize(rows)
        summary.extend(dict(wave=seed,**a) for a in compact)
        short=long.repeat.directory(seed) if seed else long.run.RUNS/"social_1214_v1"
        originals={r["record_key"]:r for r in read(short/"episodes.jsonl") if not r.get("error")}
        for row in rows:
            base=originals[row["record_key"]]
            check(base["focus"]==row["focus"] and base["evaluated_initial_correct"]==row["evaluated_initial_correct"]
                  and base["rounds"]==2 and row["rounds"]==15,"Inconsistent opening")
            item=dict(key=row["record_key"],arm=row["arm"],question=row["question"],seed=seed)
            for label,r in (("short",base),("long",row)):
                for k in ("success","pass",*TOKENS,*("focal_"+k for k in TOKENS)):
                    item[label+"_"+k]=int(r[k])
                item[label+"_corrected"]=int(r["success"] and not r["evaluated_initial_correct"])
                item[label+"_regressed"]=int(not r["success"] and r["evaluated_initial_correct"])
                for ratio in (4,5):
                    item[label+"_focal_units"+str(ratio)]=r["focal_input_tokens"]+ratio*r["focal_output_tokens"]
            comparisons.append(item)
            transcript=json.loads((folder/"transcripts"/(row["record_key"]+".json")).read_bytes())
            first=json.loads((short/base["trace"]).read_bytes())
            check(first["initial_votes"]==transcript["initial_votes"] and first["opening"]==transcript["opening"],
                  "Prefix mismatch")
            for t in transcript["turns"]:
                if t["seat"]!=row["focus"]:
                    continue
                stage=t["phase"] if t["phase"]!="discussion" else str(t["round"])
                group=phases[row["arm"],stage]
                group.update({k:t["budget"][k] for k in TOKENS})
                group["turns"]+=1
                group["bash"]+=bool(t["audit"])
                group["python"]+=t["budget"]["python_exec_calls"]>0
        print("Replayed",seed,len(rows),flush=True)
    effects=estimate(comparisons,args.seeds)
    OUT.mkdir(exist_ok=True,parents=True)
    write(OUT/"long_episodes.csv",sorted(all_rows,key=lambda r:r["record_key"]))
    write(OUT/"long_summary.csv",summary)
    write(OUT/"long_comparison.csv",comparisons)
    write(OUT/"long_effects.csv",effects)
    write(OUT/"long_rounds.csv",[dict(arm=a,stage=s,**phases[a,s]) for a in "AC" for s in
                                [*(str(i) for i in range(1,16)),"final_vote"]])
    if other:
        write(OUT/"long_extra_attempts.csv",other)
    for result in effects[:5]:
        print(result)


if __name__=="__main__":
    main()
