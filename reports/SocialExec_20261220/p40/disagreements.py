"""What conflicting evidence actually reached a decision, including later replacements and promotions."""
from collections import defaultdict
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p36.analyze import verified
from . import run
from .analyze import ROSTER

HERE,check,read=run.HERE,run.check,run.read


def decisions():
    old=run.prior
    pilot=run.pilot
    for seed in old.SEEDS:
        _,refs=pilot.controls(pilot.labels(seed))
        for rec in run.p.read_jsonl(pilot.p34.RUN/"episodes.jsonl"):
            if rec["case"] in refs:
                yield seed,read(pilot.p34.RUN/rec["trace"])
        for cohort in (old.prior,old,run):
            if cohort is run and seed not in run.SEEDS:
                continue
            for trace in verified(cohort.run_dir(seed)).values():
                yield seed,trace


def delivered(t):
    active=None
    for e in t["audit"]["bash_audit"]:
        if not e.get("result_delivered"):
            continue
        if e.get("forecast"):
            active=e["forecast"]
        trial=e.get("trial_forecast")
        if trial:
            check(active and active["version"]==e["incumbent_version"]
                  and active["cursor"]==trial["cursor"]==t["turn_idx"]-1,"pair identity")
            yield active,trial,e["call"]


def extract(seed,trace,t,views):
    pairs=list(delivered(t))
    audit=t["audit"]
    final=audit["trial_forecast"] or {}
    main=audit["forecast"] or {}
    conflicts=[item for item in pairs if item[0]["value"]!=item[1]["value"]]
    turns=t["outcome"]
    hit=int(turns["payoff"]==1)
    out=dict(arm=trace["arm_alias"],seed=seed,opponent=trace["other_roles"],turn=t["turn_idx"],
             delivered_pair=int(bool(pairs)),delivered_conflict=int(bool(conflicts)),committed_pair=int(bool(final)),
             committed_conflict=int(bool(final and main["value"]!=final["value"])),hit=hit)
    if not conflicts:
        return out,None
    a,b,call=conflicts[0]
    scores=audit.get("paired_feedback") or {}
    matching=(scores and scores["active_version"]==a["version"] and scores["active"]==a["primary"]
              and scores["trial_version"]==b["version"] and scores["trial"]==b["primary"])
    same=views[trace["case"],t["turn_idx"],t["visible_sha256"]]
    check(all(v[1]==turns["opponent_choice"] for v in same.values()),"simultaneous response mismatch")
    def fit(q):
        c=q["candidates"][q["primary"]]
        return f"{c['fit_correct']}/{c['fit_total']}"
    if main.get("version")==b["version"]:
        status="promoted"
    elif final.get("version")==b["version"]:
        status="retained"
    else:
        status="replaced" if final else "withdrawn"
    detail=dict(**out,first_conflict_call=call,active=a["primary"],active_value=a["value"],active_fit=fit(a),
                trial=b["primary"],trial_value=b["value"],trial_fit=fit(b),
                scored_before=scores["n"] if matching else 0,active_hits=scores["active_hits"] if matching else None,
                trial_hits=scores["trial_hits"] if matching else None,trial_status=status,
                choice=turns["choice"],observed=turns["opponent_choice"],visible_sha256=t["visible_sha256"],
                **{arm:same[arm][0] if arm in same else None for arm in ROSTER})
    return out,detail


def main():
    views=defaultdict(dict)
    selected=[]
    for seed,trace in decisions():
        for t in trace["turns"]:
            arm=trace["arm_alias"]
            same=views[trace["case"],t["turn_idx"],t["visible_sha256"]]
            check(arm in ROSTER and arm not in same,"duplicate decision")
            same[arm]=t["outcome"]["choice"],t["outcome"]["opponent_choice"]
            if arm in ROSTER[2:]:
                selected.append((seed,trace,t))
    audit,details=[],[]
    for args in selected:
        row,detail=extract(*args,views)
        audit.append(row)
        if detail:
            details.append(detail)
    info={}
    for arm in ROSTER[2:]:
        block=[x for x in audit if x["arm"]==arm]
        info[arm]=dict(n=len(block),**{k:sum(r[k] for r in block) for k in (
            "delivered_pair","delivered_conflict","committed_pair","committed_conflict")})
        check(len(block)==(16 if arm==run.ALIAS else 24),"cohort size")
    for opp in ("WSLS","ToM2"):
        block=[r for r in details if r["opponent"]==opp]
        info[opp]=dict(n=len(block),hits=sum(r["hit"] for r in block),
                       active_hits=sum(r["active_value"]==r["observed"] for r in block),
                       trial_hits=sum(r["trial_value"]==r["observed"] for r in block),
                       text_matched=sum(r["A"] is not None for r in block),
                       text_hits=sum(r["A"]==r["observed"] for r in block),
                       windows=len({(r["arm"],r["seed"]) for r in block}),
                       seeds=sorted({r["seed"] for r in block}))
    csv_report(HERE/"exposure.csv",audit)
    csv_report(HERE/"disagreements.csv",details)
    (HERE/"disagreements.json").write_text(json.dumps(info,indent=2)+"\n",encoding="utf-8")
    print(info)


if __name__=="__main__":
    main()
