"""Check shared openings, replay full episodes and bootstrap over questions/openings, not seeds."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_repeat as rep
import social_run as run
from measure_social import OUT, TOKENS, checked_rows, check, read, summarize, write


def audit_prefixes(source=rep):
    tasks,spec,_ = source.prefix_design()
    p = source.PREFIX
    manifest = json.loads((p/"frozen_manifest.json").read_bytes())
    check(all(manifest[k] == json.loads(json.dumps(v)) for k,v in spec.items()), "Prefix manifest")
    rows = [r for r in read(p/"episodes.jsonl") if not r.get("error")]
    check(len(tasks)==len(rows) and {t.record_key for t in tasks}=={r["record_key"] for r in rows},
          "Missing prefix")
    attempts = defaultdict(dict)
    for r in read(p/"requests.jsonl"):
        group = attempts[r["record_key"]].setdefault(r["attempt_id"], Counter())
        group["model_calls"] += 1
        group["failed"] += not r["ok"]
        group.update({k:r["usage"].get(k) or 0 for k in TOKENS})
    for r in rows:
        journal = attempts[r["record_key"]].popitem()[1]
        check(not journal["failed"] and all(journal[k]==r[k] for k in (*TOKENS,"model_calls")), "Prefix usage")
    print("Shared prefixes",len(rows),[sum(r[k] for r in rows) for k in TOKENS])
    extra = [dict(key=k,**scope) for k,group in attempts.items() for scope in group.values()]
    return rows,extra


def aggregate(rows, seeds, benches=("hb","av")):
    out = []
    detail = []
    for bench in benches:
        opening = "question" if bench=="hb" else "opening_id"
        groups = defaultdict(dict)
        for r in rows:
            if r["bench"]==bench and r["arm"] in "AC" and r["wave"] in seeds:
                key = r[opening],r["wave"]
                check(r["arm"] not in groups[key], "Repeated assignment")
                groups[key][r["arm"]] = r
        check(len(groups)==len(seeds)*(53 if bench=="hb" else 60), "Missing pairs")
        measures = ["success","focal_input_tokens","focal_output_tokens","focal_reasoning_tokens"]
        measures += ["pass","corrected","regressed"] if bench=="hb" else ["reached_three_quest_successes"]
        for k in measures:
            by_opening = defaultdict(list)
            wins = losses = raw_a = raw_c = 0
            for (case,wave),g in groups.items():
                a,c = g["A"],g["C"]
                check(a["focus"]==c["focus"],"Rotated seat mismatch")
                x,y = int(a[k]),int(c[k])
                raw_a += x
                raw_c += y
                wins += y>x
                losses += x>y
                by_opening[case].append(y-x)
                if k=="success":
                    detail.append(dict(bench=bench,case=case,wave=wave,seat=a["focus"],a=x,c=y,delta=y-x,
                                       bash=c["bash"],python=c["python"],w=c["w"],reuse=c["reuse"],
                                       input_a=a["focal_input_tokens"],input_c=c["focal_input_tokens"],
                                       output_a=a["focal_output_tokens"],output_c=c["focal_output_tokens"]))
            values = [sum(by_opening[j])/len(seeds) for j in sorted(by_opening)]
            n = len(values)
            rng = Random(121819)
            factor = 1 if k.startswith("focal_") else 100
            boots = sorted(sum(rng.choices(values,k=n))*factor/n for _ in range(10000))
            out.append(dict(bench=bench,metric=k,seeds=" ".join(map(str,seeds)),clusters=n,pairs=len(groups),
                            a=raw_a,c=raw_c,c_higher=wins,c_lower=losses,
                            delta=round(sum(values)*factor/n,2),lo=round(boots[249],2),hi=round(boots[9749],2)))
    return out,detail


def main():
    parser = ArgumentParser()
    parser.add_argument("--seeds",nargs="+",type=int,choices=rep.SEEDS,default=list(rep.SEEDS))
    args=parser.parse_args()
    rows,extra = audit_prefixes()
    OUT.mkdir(exist_ok=True,parents=True)
    write(OUT/"prefixes.csv",sorted(rows,key=lambda r:r["record_key"]))
    all_rows,per_wave = [],[]
    for seed in [0,*args.seeds]:
        if seed:
            tasks,prefixes,pairs = rep.design(seed)
            folder = rep.directory(seed)
        else:
            tasks,prefixes,pairs = run.design()
            folder = run.RUNS/"social_1214_v1"
        spec = json.loads((folder/"frozen_manifest.json").read_bytes())
        check(spec["code_and_data"]==run.sources() and spec["pairs"]==pairs,"Frozen plan")
        if seed:
            check(spec["replication_hashes"]==rep.fingerprint(), "Replication code changed")
        items,other = checked_rows(folder,tasks,prefixes)
        check(len(items)==len(tasks),f"Incomplete wave {seed}")
        if seed:
            extra.extend(other)
        compact,_,_ = summarize(items)
        per_wave.extend(dict(wave=seed,**item) for item in compact if item["bench"]!="nc" and item["arm"] in "AC")
        all_rows.extend(dict(wave=seed,**r) for r in items if r["bench"]!="nc" and r["arm"] in "AC")
        print("Verified wave",seed,len(items),flush=True)
    write(OUT/"repeat_summary.csv",per_wave)
    effects,detail = aggregate(all_rows,[0,*args.seeds])
    confirm,_ = aggregate(all_rows,args.seeds)
    write(OUT/"clustered.csv",effects+confirm)
    write(OUT/"repeat_pairs.csv",detail)
    write(OUT/"repeats.csv",sorted([r for r in all_rows if r["wave"]],key=lambda r:r["record_key"]))
    if extra:
        write(OUT/"repeat_extra_attempts.csv",extra)
    for row in effects+confirm:
        if row["metric"]=="success":
            print(row)


if __name__=="__main__":
    main()
