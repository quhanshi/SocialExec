"""Offline checks and clustered estimates for paired decisions. Do not execute checks again."""
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_feedback as fb
import social_direct as direct
import social_typed as typed
import confirm_typed
from measure_social import OUT, TOKENS, check, read, write
from socialrsi.workspace.shell import input_files


def load(seed, *, fast=False, explicit=False, confirm=False):
    source = confirm_typed if confirm else typed
    explicit = explicit or confirm
    path = source.DIRECTORY if explicit else (direct if fast else fb).folder(seed)
    planned, contexts, refs = source.design() if explicit else fb.design(seed)
    spec = json.loads((path/"frozen_manifest.json").read_bytes())
    if explicit:
        expected = source.manifest(planned, refs, spec["docker"])
        check(all(spec[k] == json.loads(json.dumps(v)) for k,v in expected.items()), "Typed schedule")
    check(spec["contexts"] == refs and spec["script"] == fb.run.hb.sha256_file(Path(fb.__file__)), "Changed context")
    if fast or explicit:
        check(spec["direct"] == fb.run.hb.sha256_file(Path(direct.__file__)) and
              spec["code_effort"]=="none", "Changed private author")
    check(spec["code_and_data"]==fb.run.sources() and spec["repeat"]==fb.repeat.fingerprint(),"Changed inputs")
    attempts = defaultdict(dict)
    for request in read(path/"requests.jsonl"):
        s = attempts[request["record_key"]].setdefault(request["attempt_id"],[])
        s.append(request)
    found = {}
    for record in read(path/"episodes.jsonl"):
        if record.get("error"):
            continue
        key = record["record_key"]
        check(key not in found,"Duplicate review")
        trace = json.loads((path/record["trace"]).read_bytes())
        bench,prompt,data,grade = contexts[key]
        check(trace["context_sha256"]==sha256(json.dumps(prompt,ensure_ascii=False).encode()).hexdigest(),
              "Context mismatch")
        check(trace["draft"] == prompt["draft"] and trace["record_key"] == key,"Changed draft")
        check(grade(json.dumps(trace["draft"]))==record["draft"],"Draft grade")
        order = trace["attempt_order"]
        check(sorted(order)==sorted(fb.BRANCHES),"Branches")
        check(all(grade(trace["answers"][k])==record["results"][k] for k in order),"Regrade")
        reqs = attempts[key].popitem()[1]
        check(len(reqs)==7 and all(r["ok"] for r in reqs),"Request mismatch")
        for name,req in zip(trace["author_order"]+order,reqs,strict=True):
            check(all(req["usage"][k]==record["usage"][name][k] for k in TOKENS),"Usage mismatch")
        digests = {k:sha256(v).hexdigest() for k,v in input_files(**data).items()}
        check(len(trace["audit"]) <= 1,"More than one program")
        code = fb.strip_fence(trace["notes"]["code"])
        boundary = "PY_" + sha256(code.encode()).hexdigest()[:20]
        for a in trace["audit"]:
            check(a["input_sha256"]==digests,"Projection")
            check(a["command"]==f"python - <<'{boundary}'\n{code}\n{boundary}","Script mismatch")
        results = record["results"]
        audit = trace["audit"]
        err = audit[0]["stderr"] if audit else ""
        ran = int(bool(audit) and not audit[0]["exit_code"] and not audit[0]["warning"]
                  and bool(audit[0]["stdout"].strip()))
        check(ran == record["success"], "Program execution label")
        wave = int(key.rsplit("_r",1)[1].split("_")[0]) if explicit else seed
        row = dict(bench=bench,seed=wave,case=record["case"],key=key,ran=ran,
                   list_attribute=int("AttributeError: 'list' object has no attribute" in err),
                   syntax_error=int("SyntaxError:" in err),
                   at_cap=int(trace["usage"]["code"]["output_tokens"]==fb.run.POLICY.max_tokens_per_call),
                   empty_code=int(not code.strip()),context=trace["context_sha256"],
                   orig=record["draft"]["correct"],code_chars=len(code),out_chars=len(trace["output"]),
                   invalid=sum(1-r["valid"] for r in results.values()))
        for name in ["text","hidden","shown"]:
            group = [r for k,r in results.items() if k.startswith(name)]
            row[name] = sum(r["correct"] for r in group)/len(group)
            row[name+"_change"] = sum(r["choice"]!=record["draft"]["choice"] for r in group)/len(group)
            row[name+"_fix"] = row[name]*(1-row["orig"])
            row[name+"_harm"] = (1-row[name])*row["orig"]
        h1,h2,r1,r2 = [results[k]["choice"] for k in ("hidden1","hidden2","shown1","shown2")]
        row["same_disagreement"] = ((h1!=h2)+(r1!=r2))/2
        row["cross_disagreement"] = sum(h!=r for h in (h1,h2) for r in (r1,r2))/4
        for field in TOKENS:
            row[field] = sum(r["usage"][field] for r in reqs)
            check(row[field]==record[field],"Total tokens")
            for part in ["code","note",*fb.BRANCHES]:
                row[part+"_"+field]=record["usage"][part][field]
        if fast or explicit:
            check(not row["code_reasoning_tokens"], "Code author thinking active")
        found[key] = row
    check(set(found)=={t.record_key for t in planned},"Incomplete reviews")
    other = [dict(key=k, n=len(reqs), **{f:sum(r["usage"].get(f) or 0 for r in reqs) for f in TOKENS})
             for k,groups in attempts.items() for reqs in groups.values()]
    return list(found.values()),other


def estimates(rows):
    summary=[]
    for bench in ("hb","av"):
        for successful_only in (False,True):
            group = [r for r in rows if r["bench"]==bench and (not successful_only or r["ran"])]
            if not group:
                continue
            clusters=defaultdict(list)
            for row in group:
                clusters[row["case"]].append(row)
            def average(field,cases):
                return sum(t[field] for t in cases)/len(cases)
            d = dict(bench=bench,scope="successful" if successful_only else "all",n=len(group),clusters=len(clusters),
                     ran=sum(r["ran"] for r in group),invalid=sum(r["invalid"] for r in group),
                     at_cap=sum(r["at_cap"] for r in group),empty_code=sum(r["empty_code"] for r in group))
            for field in ("orig","text","hidden","shown","text_fix","text_harm","hidden_fix","hidden_harm",
                          "shown_fix","shown_harm","same_disagreement","cross_disagreement"):
                d[field+"_pct"] = round(100*average(field,group),2)
            for ref in ("hidden","text"):
                diffs = [average("shown",v)-average(ref,v) for _,v in sorted(clusters.items())]
                rng = Random(20261218)
                n = len(diffs)
                boot = sorted(100*sum(rng.choices(diffs,k=n))/n for _ in range(10000))
                d["vs_"+ref+"_cluster_pp"]=round(100*sum(diffs)/n,2)
                d["vs_"+ref+"_lo"]=round(boot[249],2)
                d["vs_"+ref+"_hi"]=round(boot[9749],2)
            for k in TOKENS:
                d[k] = sum(r[k] for r in group)
            summary.append(d)
    return summary


def compare_authors(rows):
    original = {}
    for seed in range(4):
        for r in load(seed, fast=True)[0]:
            if r["bench"] == "av":
                original[r["key"]] = r
    check(len(original) == len(rows) == 130, "Missing decisions")
    out = []
    for metric in ("ran", "list_attribute", "syntax_error"):
        groups = defaultdict(list)
        a = c = gains = losses = 0
        for b in rows:
            prev = original[b["key"]]
            check(all(b[k] == prev[k] for k in ("seed", "case", "context", "orig")), "Draft mismatch")
            x, y = prev[metric], b[metric]
            a += x
            c += y
            gains += y > x
            losses += y < x
            groups[b["case"]].append(y - x)
        d = [sum(v)/len(v) for _,v in sorted(groups.items())]
        rng = Random(121837)
        n = len(d)
        boot = sorted(sum(rng.choices(d,k=n))*100/n for _ in range(10000))
        out.append(dict(metric=metric, paired=len(rows), openings=n, direct=a, typed=c,
                        higher=gains, lower=losses, cluster_pp=round(100*sum(d)/n,2),
                        lo=round(boot[249],2), hi=round(boot[9749],2)))
    return out


def main():
    p=ArgumentParser()
    p.add_argument("--seeds",type=int,nargs="+",default=[0,1,2,3])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--direct",action="store_true")
    mode.add_argument("--typed",action="store_true")
    mode.add_argument("--confirm",action="store_true")
    opts=p.parse_args()
    rows,extra=[],[]
    for s in ([None] if opts.typed or opts.confirm else opts.seeds):
        data,other=load(s,fast=opts.direct,explicit=opts.typed,confirm=opts.confirm)
        rows.extend(data)
        extra.extend(other)
    summary=estimates(rows)
    OUT.mkdir(exist_ok=True,parents=True)
    name="confirm_typed" if opts.confirm else "typed" if opts.typed else "direct" if opts.direct else "feedback"
    if opts.typed:
        compared = compare_authors(rows)
        print(compared)
        write(OUT/"typed_comparison.csv", compared)
    write(OUT/(name+".csv"),sorted(rows,key=lambda r:r["key"]))
    write(OUT/(name+"_effects.csv"),summary)
    if extra:
        write(OUT/(name+"_extra_attempts.csv"),extra)
    for row in summary:
        print(*(row[k] for k in ("bench","scope","n","clusters","ran","invalid","orig_pct","text_pct",
                                 "hidden_pct","shown_pct","vs_hidden_cluster_pp","vs_hidden_lo","vs_hidden_hi")))


if __name__=="__main__":
    main()
