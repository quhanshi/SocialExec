"""Rebuild both branches from native histories, rerender the prompts and audit every request."""
from dataclasses import replace
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p36.check_series import verify_files
from reports.SocialExec_20261220.p37.analyze import rebuild
from .run import HERE, RUN, ARMS, REPEATS, MAX_REQUESTS, DISPLAY, prev, check, read, p, sha256_file


def totals(rows):
    valid = [x for x in rows if x["choice"] is not None]
    fields = ("input_tokens","cached","uncached","output_tokens","reasoning_tokens","tokens")
    return dict(n=len(rows),valid=len(valid),hits=sum(x["payoff"]==1 for x in valid),
                chose_high=sum(x["higher_fit"] for x in valid),
                **{k:sum(x[k] for x in rows) for k in fields})


def verify():
    # Do not require the current checkout to be the version used to sample P37 or P38.
    verify_files(RUN)
    probes,grid,earlier,archive = rebuild()
    m,prompts = read(RUN/"frozen_manifest.json"),read(HERE/"inputs.json")
    templates=sorted((u for u in grid if u.arm==DISPLAY),key=lambda u:u.other_roles)
    tasks=[replace(u,arm=arm,arm_alias=arm,repeat=i,run_mode="p38_evidence")
           for i in range(REPEATS) for j,u in enumerate(templates)
           for arm in (ARMS[::-1] if (i+j)%2 else ARMS)]
    check([t.manifest_entry() for t in tasks]==m["tasks"] and [t.record_key for t in tasks]==m["keys"]
          and all(m[k]==earlier[k] for k in ("budget","model","effort","upstream"))
          and m["extra"]["probes"]==earlier["extra"]["probes"] and set(prompts)==set(probes)
          and {k:{a:p._digest(v) for a,v in x.items()} for k,x in prompts.items()}==m["extra"]["prompts"],
          "manifest or prompts")
    for k,x in prompts.items():
        sys,msgs = p.SEATS["rhs"]().render_turn_prompt(probes[k][0],prev.SEAT)
        check(x["Text"]==dict(system=sys,user=msgs[0]["content"]) and
              x["Evidence"]==archive[k][DISPLAY],"native control")
    ledger = read(RUN/"progress.json")
    check(ledger["state"]!="running" and not ledger["retries"],"in progress or retry")
    usage = ledger["usage"]
    calls = list(p.read_jsonl(RUN/"requests.jsonl"))
    check(len(calls)==usage["requests"]<=MAX_REQUESTS and len({q["request_id"] for q in calls})==len(calls)
          and len({q["record_key"] for q in calls})==len(calls),"physical requests")
    requests = {q["record_key"]:q for q in calls if q["ok"]}
    expected = {t.record_key:t.manifest_entry() for t in tasks}
    rows = []
    for x in p.read_jsonl(RUN/"episodes.jsonl"):
        k,arm,key = x["case"],x["arm"],x["record_key"]
        q = requests.pop(key)
        check(all(x[field]==v for field,v in expected.pop(key).items()) and x["model_calls"]==1 and
              x["tool_calls"]==0 and q["model"]==x["model"] and q["turn_idx"]==x["turn"],"request")
        check(x["prompt_sha256"]==p._digest(prompts[k][arm]),"rendering")
        view,targets = probes[k]
        a,_,_ = p.SEATS["rhs"]().parse_action(view,prev.SEAT,x["submitted"])
        choice = a.payload["action"] if a else None
        check(x["choice"]==choice and x["payoff"]==targets.get(choice,{}).get("payoff"),"native score")
        u = q["usage"]
        check(all(u[v]==x[v] for v in ("input_tokens","output_tokens","reasoning_tokens")) and
              0<=u["cached_input_tokens"]<=x["input_tokens"],"usage")
        higher = m["extra"]["probes"][k]["cards"][1]["value"]
        rows.append(dict(case=k,opponent=x["other_roles"],turn=x["turn"],arm=arm,repeat=x["repeat"],
                         choice=choice,observed=targets[0]["opponent_choice"],payoff=x["payoff"],
                         higher_fit=int(choice==higher) if choice is not None else None,
                         input_tokens=x["input_tokens"],cached=u["cached_input_tokens"],
                         uncached=x["input_tokens"]-u["cached_input_tokens"],output_tokens=x["output_tokens"],
                         reasoning_tokens=x["reasoning_tokens"],tokens=x["input_tokens"]+x["output_tokens"],
                         finish=x["finish_reason"],prompt_sha256=x["prompt_sha256"],submitted=x["submitted"]))
    check(not requests,"unmatched successful requests")
    rows.sort(key=lambda x:(x["case"],x["repeat"],x["arm"]))
    complete = not expected and all(x["choice"] is not None for x in rows)
    if complete:
        check(ledger["state"]=="completed" and len(rows)==MAX_REQUESTS,"coverage")
        for field in ("input_tokens","output_tokens","reasoning_tokens"):
            check(usage[field]==totals(rows)[field],"ledger")
        for case in probes:
            for arm in ARMS:
                matches = [x for x in rows if x["case"]==case and x["arm"]==arm]
                check(len({x["prompt_sha256"] for x in matches})==1 and
                      sorted(x["repeat"] for x in matches)==list(range(REPEATS)),"repetitions")
    groups = {g:{a:totals([r for r in rows if r["arm"]==a and (g=="all" or r["opponent"]==g)])
                 for a in ARMS} for g in ("WSLS","ToM2","all")}
    summary = dict(complete=complete,missing=list(expected),invalid=sum(x["choice"] is None for x in rows),
                   requests=len(calls),unpriced=usage["unpriced_requests"],counts=groups,
                   manifest_sha256=sha256_file(RUN/"frozen_manifest.json"))
    if rows:
        csv_report(HERE/"responses.csv",rows)
    (HERE/"summary.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
    print(summary)


if __name__=="__main__":
    verify()
