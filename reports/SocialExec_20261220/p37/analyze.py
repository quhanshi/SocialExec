"""Verify prompts, actions, native outcomes, usage and single-factor paired differences."""
from collections import Counter
from itertools import product
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p36.check_series import verify_files
from .run import HERE, RUN, CELLS, SEAT, check, read, p, plan, pilot, MAX_REQUESTS, sha256_file


def check_prompts(prompts, details):
    """Check the factorial perturbations independently of the renderer."""
    for k,grid in prompts.items():
        a,b = details[k]["cards"]
        check(set(grid)==set(CELLS) and len({x["system"] for x in grid.values()})==1,"grid")
        stem = grid["fit0_swap0_reverse0"]["user"].rsplit("\n",2)[0]
        for cell,text in grid.items():
            fit,swap,rev = CELLS[cell]
            base,*lines = text["user"].rsplit("\n",2)
            check(stem==base and len(lines)==2,"identical history")
            for i,line in enumerate(lines):
                fields = line.split(" | ")
                ref = (b,a)[i] if rev else (a,b)[i]
                role = "trial" if ref==b else "active"
                if swap:
                    role = "active" if role=="trial" else "trial"
                check(len(fields)==3+fit and fields[:3]==[role,ref["name"],f"predicted opponent choice {ref['value']}"],
                      "identity perturbation")
                if fit:
                    check(fields[-1]==f"past fit {ref['hits']}/{ref['n']}","not the committed fit")


def contrasts(rows):
    output = []
    lookup = {(r["case"],r["fit"],r["swapped"],r["reversed"]):r for r in rows}
    for k in sorted({r["case"] for r in rows}):
        for j,factor in enumerate(("show_fit","swap_role","reverse_order")):
            for bits in product(range(2),repeat=3):
                if bits[j]:
                    continue
                flipped = list(bits)
                flipped[j] = 1
                left,right = (lookup.get((k,*v)) for v in (bits,flipped))
                if not left or not right or left["choice"] is None or right["choice"] is None:
                    continue
                delta = right["higher_fit"]-left["higher_fit"]
                output.append(dict(case=k,opponent=left["opponent"],factor=factor,
                                   before=left["cell"],after=right["cell"],before_choice=left["choice"],
                                   after_choice=right["choice"],toward_higher=delta,hit_change=right["hit"]-left["hit"]))
    return output


def aggregate(rows,pairs):
    counts = {}
    for g in ("all","WSLS","ToM2"):
        block = [r for r in rows if g=="all" or r["opponent"]==g]
        d = {}
        for fit in (0,1):
            valid = [r for r in block if r["choice"] is not None and r["fit"]==fit]
            d[f"fit{fit}"] = dict(n=len(valid),**{key:sum(x[key] for x in valid)
                                             for key in ("higher_fit","hit","follow_active","follow_first")})
        for factor in ("show_fit","swap_role","reverse_order"):
            subset = [r for r in pairs if r["factor"]==factor and (g=="all" or r["opponent"]==g)]
            freq = Counter(r["toward_higher"] for r in subset)
            d[factor] = dict(pairs=len(subset),to_high=freq[1],to_low=freq[-1],unchanged=freq[0])
        counts[g] = d
    return counts


def rebuild():
    """Source identity comes from the snapshot. Reconstruct every study setting and prompt separately."""
    verify_files(RUN)
    probes,tasks,current,prompts = plan()
    m=read(RUN/"frozen_manifest.json")
    def settings(manifest):
        return {k:v for k,v in manifest.items() if k!="hashes"}
    check(settings(current)==settings(m) and prompts==read(HERE/"inputs.json"),"input or setting drift")
    check_prompts(prompts,m["extra"]["probes"])
    return probes,tasks,m,prompts


def main():
    probes,tasks,m,prompts = rebuild()
    ledger = read(RUN/"progress.json")
    check(ledger["state"]!="running" and not ledger["retries"],"check completion or retries")
    calls = list(p.read_jsonl(RUN/"requests.jsonl"))
    usage = ledger["usage"]
    check(len(calls)==usage["requests"]<=MAX_REQUESTS and len({x["request_id"] for x in calls})==len(calls),
          "physical calls")
    qmap = {q["record_key"]:q for q in calls if q["ok"]}
    by_key = {x.record_key:x.manifest_entry() for x in tasks}
    rows = []
    for x in p.read_jsonl(RUN/"episodes.jsonl"):
        key = x["record_key"]
        q = qmap.pop(key)
        check(all(x[v]==w for v,w in by_key.pop(key).items()) and q["model"]==pilot.MODEL and
              x["model_calls"]==1 and x["tool_calls"]==0,"session")
        k,cell = x["case"], x["arm"]
        check(q["turn_idx"]==x["turn"] and x["prompt_sha256"]==p._digest(prompts[k][cell]),"prompt")
        visible,targets = probes[k]
        a,_,_ = p.SEATS["rhs"]().parse_action(visible,SEAT,x["submitted"])
        choice = a.payload["action"] if a else None
        check(x["choice"]==choice and x["payoff"]==targets.get(choice,{}).get("payoff"),"reparse")
        check(all(q["usage"][u]==x[u] for u in ("input_tokens","output_tokens","reasoning_tokens")),"tokens")
        fit,swap,rev = CELLS[cell]
        cards = m["extra"]["probes"][k]["cards"]
        def follows(index):
            return int(choice==cards[index]["value"]) if choice is not None else None
        rows.append(dict(case=k,opponent=x["other_roles"],turn=x["turn"],cell=cell,
                         fit=fit,swapped=swap,reversed=rev,choice=choice,
                         higher_fit=follows(1),follow_active=follows(swap),follow_first=follows(rev),
                         payoff=x["payoff"],hit=int(x["payoff"]==1) if choice is not None else None,
                         finish=x["finish_reason"],input_tokens=x["input_tokens"],output_tokens=x["output_tokens"],
                         reasoning_tokens=x["reasoning_tokens"],prompt_sha256=x["prompt_sha256"],
                         submitted=x["submitted"]))
    check(not qmap,"unmatched request")
    rows.sort(key=lambda x:(x["case"],x["cell"]))
    pairs = contrasts(rows)
    complete = len(rows)==MAX_REQUESTS and all(x["choice"] is not None for x in rows)
    if complete:
        check(ledger["state"]=="completed" and len(pairs)==24 and not by_key,"pair coverage")
    results = dict(complete=complete,missing=list(by_key),invalid=sum(x["choice"] is None for x in rows),
                   counts=aggregate(rows,pairs),usage={k:usage[k] for k in ("requests","input_tokens",
                     "cached_input_tokens","uncached_input_tokens","output_tokens","reasoning_tokens","unpriced_requests")},
                   manifest_sha256=sha256_file(RUN/"frozen_manifest.json"))
    if rows:
        csv_report(HERE/"responses.csv",rows)
    if pairs:
        csv_report(HERE/"pairs.csv",pairs)
    (HERE/"summary.json").write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")
    print(results)


if __name__=="__main__":
    main()
