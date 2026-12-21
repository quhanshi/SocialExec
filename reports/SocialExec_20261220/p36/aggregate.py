"""Reconcile the three matched development seeds. No model calls or program execution."""
from collections import Counter, defaultdict
import csv
import json

from .run import HERE, ALIAS, ARM, p, pilot, run_dir, read, check, sha256_file
from .analyze import COUNTS, verified
from reports.SocialExec_20261220.audit import csv_report

ARMS = ("A","SocialExecV3",ALIAS)


def agreement(rows):
    wins = Counter()
    for r in rows:
        for k in ARMS[:2]:
            diff = r[ALIAS]-r[k]
            wins[(k,"win" if diff>0 else "tie" if diff==0 else "loss")] += 1
    return {k:{s:wins[k,s] for s in ("win","tie","loss")} for k in ARMS[:2]}


def summarize():
    cases,conflicts,programs = [],[],[]
    signature = None
    metrics = defaultdict(Counter)
    originals = {row["case"]:read(pilot.p34.RUN/row["trace"])
                 for row in p.read_jsonl(pilot.p34.RUN/"episodes.jsonl") if row["arm_alias"]=="A"}
    for seed in pilot.SEEDS:
        run = run_dir(seed)
        info = read(HERE/seed/"summary.json")
        traces = verified(run)
        m = read(run/"frozen_manifest.json")
        check(info["sha256"] == sha256_file(run/"frozen_manifest.json"), "manifest")
        sig = (m["hashes"], m["budget"],m["shell_workspaces"][ARM],m["docker_image_id"],
               m["model"],m["extra"]["limits"])
        if signature is None:
            signature = sig
        check(sig==signature,"do not pool different versions or budgets")
        with (HERE/seed/"turns.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        for pair in info["cases"]:
            case,opp = pair["case"],pair["opponent"]
            check(all(pair[k]["valid"]==4 for k in ARMS),"short path")
            items = [r for r in rows if r["opponent"]==opp]
            v42 = [r for r in items if r["arm"]==ALIAS]
            native = traces[case]["turns"]
            shared = [t["turn_idx"] for t,old in zip(native,originals[case]["turns"],strict=True)
                      if t["visible_sha256"]==old["visible_sha256"]]
            check(shared and shared[0]==13,"Text opening")
            for k in ARMS:
                block=[r for r in items if r["arm"]==k]
                fields = ("manual automatic auto_ok errors registered agreement pred_hit model_calls tool_calls "
                          "input_tokens cached uncached cache_unknown_input output_tokens tokens reasoning_tokens "
                          "tool_reply_tokens final_reply_tokens partial_tokens repair length_stops").split()
                if k==ALIAS:
                    fields.extend((*COUNTS,"feedback_for_final"))
                counts = {col:sum(int(r[col] or 0) for r in block) for col in fields}
                counts["bash_s"] = sum(float(r["bash_s"]) for r in block)
                counts.update(n=len(block),hits=sum(int(r["payoff"])==1 for r in block),
                              net=sum(int(r["payoff"]) for r in block))
                check(counts["hits"]==pair[k]["hits"] and counts["tokens"]==pair[k]["tokens"],"window total")
                for scope in ("all",opp):
                    metrics[scope,k].update(counts)
            cases.append(dict(seed=seed,opponent=opp,**{k:pair[k]["hits"] for k in ARMS},
                              text_same_views=" ".join(map(str,shared)),tokens=pair[ALIAS]["tokens"],
                              registered=sum(int(r["registered"]) for r in v42),
                              paired=sum(int(r["paired"]) for r in v42),
                              conflicts=sum(int(r["conflict"]) for r in v42),
                              promotions=sum(int(r["promoted"]) for r in v42)))
            for t,r in zip(native,v42,strict=True):
                check(int(r["turn"])==t["turn_idx"],"order")
                fc = t["audit"].get("forecast") or {}
                alt = t["audit"].get("trial_forecast") or {}
                cands = [*fc.get("candidates",{}).values(),*alt.get("candidates",{}).values()]
                usable = [c for c in cands if c["value"] is not None]
                pair_row = dict(seed=seed,opponent=opp,turn=t["turn_idx"],active=fc.get("primary"),
                                primary=fc.get("value"),proposed=alt.get("primary"),trial=alt.get("value"),
                                entry_feedback_n=r["online_before"],paired_prior_n=r["final_prior_n"],
                                feedback_for_final=int(r["feedback_for_final"]),
                                action=r["choice"],observed=r["target"],repair=int(r["repair"]),
                                hit=int(r["payoff"])==1,first_on_pair=int(r["final_prior_n"]=="0"),
                                conflict=int(r["conflict"]),trial_match=int(r["trial_agreement"]),
                                rationale=json.loads(t["submitted"]).get("reasoning",""))
                if int(r["conflict"]):
                    conflicts.append(pair_row)
                outcome = t["outcome"]["opponent_choice"]
                available = any(c["value"]==outcome for c in usable)
                programs.append(dict(**pair_row,has_correct_candidate=int(available),eligible=len(usable),
                                    alternatives=len(set(c["value"] for c in usable)),tokens=r["tokens"]))
        check(info["totals"][ALIAS]["tokens"]==sum(int(r["tokens"]) for r in rows if r["arm"]==ALIAS),
              "seed tokens")
    check(len(cases)==6 and len(programs)==24,"RHS coverage")
    scores = {s:{k:dict(metrics[s,k]) for k in ARMS} for s in ("all","WSLS","ToM2")}
    for k in ARMS:
        row=scores["all"][k]
        check(row["n"]==24 and row["input_tokens"]==row["cached"]+row["uncached"]+row["cache_unknown_input"]
              and row["tokens"]==row["input_tokens"]+row["output_tokens"],"token identity")
    misses = [r for r in programs if not r["hit"]]
    errors = dict(no_prediction=sum(not r["eligible"] for r in misses),
                  no_correct_candidate=sum(bool(r["eligible"]) and not r["has_correct_candidate"] for r in misses),
                  correct_candidate_present=sum(r["has_correct_candidate"] for r in misses))
    check(sum(errors.values())==len(misses),"error partition")
    results = dict(totals=scores,window_wins=agreement(cases),misses=errors,
                   correct_active_when_conflict=sum(x["primary"]==int(x["observed"]) for x in conflicts),
                   followed_trial_when_conflicted=sum(x["trial_match"] for x in conflicts),
                   conflict_after_entry_feedback=sum(bool(x["entry_feedback_n"]) for x in conflicts),
                   conflict_after_same_pair_feedback=sum(x["feedback_for_final"] for x in conflicts))
    (HERE/"aggregate.json").write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")
    csv_report(HERE/"cases.csv",cases)
    csv_report(HERE/"decisions.csv",programs)
    if conflicts:
        csv_report(HERE/"conflicts.csv",conflicts)
    print(scores["all"],results["window_wins"],errors)


if __name__=="__main__":
    summarize()
