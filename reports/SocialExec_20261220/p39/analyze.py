"""Reconcile one real P39 batch to native P36 and P34 controls. Never request a model."""
import argparse
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p35 import analyze as stats
from reports.SocialExec_20261220.p36.analyze import inspect_trace, verified, COUNTS
from .run import ALIAS, ARM, HERE, SEEDS, prior, pilot, run_dir, check, read, p, sha256_file

ROSTER = ("A","SocialExecV3",prior.ALIAS,ALIAS)
EXTRA = ("auto_registered","active_reused","warnings","duplicates","duplicate_pairs","brief","expanded",
         "details","first_overhead_chars","first_system_chars","first_user_chars","changed_action","trial_action")
FIELDS = ("case","seed","opponent","turn","arm","choice","target","payoff","manual","automatic",
          "auto_ok","errors","primary","prediction","pred_hit","agreement","scheduled_prediction",
          "registered","feedback_shown","review_due","model_calls","tool_calls","bash_s","repair","length_stops",
          "input_tokens","cached","uncached","cache_unknown_input","output_tokens","reasoning_tokens",
          "tool_reply_tokens","final_reply_tokens","partial_tokens","tokens",*EXTRA,*COUNTS,
          "online_before","final_prior_n","feedback_for_final","trial_prediction","trial_name","reasoning")


def inspect(trace,block,*,compact_arms=(ALIAS,)):
    inspect_trace(trace,block)
    last = None
    for t,r in zip(trace["turns"],block,strict=True):
        audit = t["audit"]
        events = audit["bash_audit"]
        active,trial = audit["forecast"] or {},audit["trial_forecast"] or {}
        compact = r["arm"] in compact_arms
        duplicates = warnings = 0
        for f in (active,trial):
            if not f or not compact:
                continue
            check(f["groups"][0][0]==f["primary"] and
                  sorted(n for g in f["groups"] for n in g)==sorted(f["candidates"]),"group coverage")
            duplicates += len(f["candidates"])-len(f["groups"])
            warnings += len(f.get("reversed_args",[]))
        scheduled = next((e for e in events if e.get("scheduled_check") and e.get("forecast")),None)
        auto = bool(scheduled and scheduled["result_delivered"])
        reused = bool(auto and last and scheduled["forecast"]["version"]==last)
        last = active.get("version")
        check(not auto or scheduled["forecast"]["cursor"]==t["turn_idx"]-1,"stale program")
        check(not t["used_fallback"] and not audit.get("program_submitted"),"autonomous action required")
        reply = json.loads(t["submitted"])
        check(reply["action"]==r["choice"],"native action")
        system,user=t["first"]["system"],t["first"]["user"]
        check(not any(s in system+user for s in ("WSLS","ToM2","q_truth","b_truth",f"Round {t['turn_idx']}: you=")),
              "leak")
        if compact:
            check(all(e.get("evidence_mode") in ("brief","expanded") for e in events
                      if e.get("forecast") or e.get("trial_forecast")),"mode")
        dup_pair = bool(trial and active["primary_fit"]==trial["primary_fit"] and active["value"]==trial["value"])
        r.update(auto_registered=int(auto),active_reused=int(reused),warnings=warnings if compact else None,
                 duplicates=duplicates if compact else None,duplicate_pairs=int(dup_pair),
                 brief=sum(e.get("evidence_mode")=="brief" for e in events) if compact else None,
                 expanded=sum(e.get("evidence_mode")=="expanded" for e in events) if compact else None,
                 details=sum("_runs/rules.txt" in e["command"] for e in events),
                 changed_action=int(bool(active) and r["choice"]!=active["value"]),
                 trial_action=int(bool(trial) and r["choice"]==trial["value"]),reasoning=reply.get("reasoning",""))


def counts(rows):
    totals = stats.totals(rows)
    for col in (*COUNTS,*EXTRA,"feedback_for_final"):
        xs=[r[col] for r in rows if r.get(col) is not None]
        if xs:
            totals[col]=sum(xs)
    check(totals["valid"]==totals["n"] and totals["tokens"]==totals["input_tokens"]+totals["output_tokens"]
          and totals["input_tokens"]==totals["cached"]+totals["uncached"]+totals["cache_unknown_input"],
          "short decisions or unaccounted usage")
    return totals


def inspect_window(source,block,opening,*,compact_arms=(ALIAS,)):
    inspect(source,block,compact_arms=compact_arms)
    check(source["turns"][0]["visible_sha256"]==opening["visible_sha256"],"opening")
    for r,t in zip(block,source["turns"],strict=True):
        sys0,body0=native_prompt(t["first"],t["turn_idx"])
        first=t["first"]
        r["first_system_chars"]=len(first["system"])-len(sys0)
        r["first_user_chars"]=len(first["user"])-len(body0)
        r["first_overhead_chars"]=r["first_system_chars"]+r["first_user_chars"]


def analyze(seed,*,publish=True):
    root,base=run_dir(seed),prior.run_dir(seed)
    now,old=verified(root),verified(base)
    manifest,new_data=stats.load(root)
    m,old_data=stats.load(base)
    original,archive=stats.load(stats.ARCHIVE)
    check(m["budget"]==manifest["budget"]==original["budget"] and manifest["arms"]==[ARM],"budget")
    combined=archive|old_data|new_data
    check(len(new_data)==len(old_data)==2 and set(now)==set(old),"episodes")
    cases,rows = [],[]
    for case in sorted(now):
        identity,opening,_=new_data[case,ALIAS]
        condition=now[case]["other_roles"]
        pair=dict(case=case,seed=seed,opponent=condition)
        for arm in ROSTER:
            signature,obs,block=combined[case,arm]
            check(signature==identity and obs==opening and len(block)==4,"unpaired case")
            for r in block:
                r.update(case=case)
            if arm in (prior.ALIAS,ALIAS):
                source = (now if arm==ALIAS else old)[case]
                inspect_window(source,block,opening)
            pair[arm]=counts(block)
            rows.extend(block)
        pair["same_views_as_v42"]=[x["turn_idx"] for x,y in zip(now[case]["turns"],old[case]["turns"],strict=True)
                                   if x["visible_sha256"]==y["visible_sha256"]]
        check(pair["same_views_as_v42"][0]==13,"first state")
        cases.append(pair)
    totals={k:counts([r for r in rows if r["arm"]==k]) for k in ROSTER}
    usage=read(root/"progress.json")["usage"]
    check(all(usage[k]==totals[ALIAS][k] for k in ("input_tokens","output_tokens","reasoning_tokens"))
          and usage["requests"]==totals[ALIAS]["model_calls"] and not usage["failed_requests"],"request totals")
    data=dict(seed=seed,cases=cases,totals=totals,digest=sha256_file(root/"frozen_manifest.json"),
              unpriced=usage["unpriced_requests"],seconds=sum(r["elapsed_s"] for r in now.values()))
    if not publish:
        return data,rows
    dest=HERE/seed
    dest.mkdir(exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    csv_report(dest/"turns.csv",[{k:r.get(k) for k in FIELDS} for r in rows])
    print(seed,[{k:(c[k]["hits"],c[k]["tokens"]) for k in ROSTER} for c in cases])
    print({k:totals[ALIAS][k] for k in ("hits","tokens","model_calls","manual","automatic","registered",
          "active_reused","errors","paired","conflict","warnings","brief","expanded")})
    return data,rows


def native_prompt(first,turn):
    # P34's native prompt was independently checked by the P34/P35 engine verifier.
    # The schema boundary is explicit, so no private historical content is counted as native.
    native_system,sep,_=first["system"].partition("\n\n")
    suffix='Output STRICT JSON only: {"action": 0 or 1, "reasoning": "short reason"}'
    native,marker,_=first["user"].partition(suffix)
    check(sep and marker and native.startswith(f"Current round: {turn} / 50"),"RHS template")
    return native_system,native+marker


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",required=True,choices=SEEDS)
    analyze(parser.parse_args().seed)
