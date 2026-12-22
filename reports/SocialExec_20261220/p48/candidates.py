"""Map every model-defined candidate to the terminal event for that holding. No guest or model calls."""
from math import fsum, isclose
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p46.groups import rows
from socialrsi.workspace.branches import render
from .run import HERE, ORDER, V, p, check, read, folder
from .audit import compact


def fixed_decisions():
    decisions = {int(r["slot"]):r for r in rows(HERE/"decisions.csv")}
    for i,arm in enumerate(ORDER,1):
        if arm != V or decisions[i]["status"] != "complete":
            continue
        root = folder(i)
        episode, = p.read_jsonl(root/"episodes.jsonl")
        t, = read(root/episode["trace"])["turns"]
        yield i,decisions[i],t


def analyze(decisions=None):
    """The caller verifies the public history before supplying a second decision."""
    legal = {r["offer"]:r for r in rows(HERE/"actions.csv")}
    by_action = {r["action"]:r["offer"] for r in legal.values() if r["action"] in ("withdraw","accept")}
    data, tables, receipts = [], [], {}
    inputs = fixed_decisions() if decisions is None else decisions
    for i,result,t in inputs:
        check(t["turn_idx"]==2 and t["round_no"]==3 and result["arm"]==V and result["status"]=="complete",
              "not a completed workspace response to this counteroffer")
        a = t["audit"]
        choice = a.get("action_comparison")
        if not choice:
            continue
        item, = [e for e in a["bash_audit"] if e["call"] == choice["call"]]
        table = item["comparison"]
        check(table["version"] == choice["version"] and item["result_delivered"] and
              choice["selected"] == item.get("comparison_committed") and table["cursor"] == 2, "comparison drift")
        receipts[i] = render(table)
        candidate = []
        for j,r in enumerate(table["rows"]):
            action = r["action"]
            key = compact(action["offer"]) if action["action"]=="propose" else by_action[action["action"]]
            outcome = legal[key]
            target = outcome["response"] or "end"
            dist = {k:(p0,u) for k,p0,u in r["responses"]}
            check(isclose(fsum(p0 for p0,_ in dist.values()),1,abs_tol=1e-8)
                  and isclose(fsum(p0*u for p0,u in dist.values()),r["expected"],abs_tol=1e-6),"model expectation")
            selected = int(choice["selected"]==j)
            if selected:
                check(action==a["submitted_action"]["payload"] and outcome["score"]==result["score"], "choice")
            # Response substitution is diagnostic only. An unlisted outcome has no stated utility.
            candidate.append(dict(slot=i,sample=int(result["sample"]),row=j+1,action=action["action"],
                                  offer=key,selected=selected,model_mean=r["expected"],
                                  prob_accept=dist.get("accept",(None,None))[0],
                                  prob_counter=dist.get("propose",(None,None))[0],
                                  prob_withdraw=dist.get("withdraw",(None,None))[0],
                                  observed_if_played=target,assigned_probability=dist.get(target,(0,None))[0],
                                  stated_value_for_reply=dist.get(target,(0,None))[1],score=int(outcome["score"])))
        peak = max(z["model_mean"] for z in candidate)
        for z in candidate:
            z["top_estimate"] = int(z["model_mean"]==peak)
        data.extend(candidate)
        best_listed = max(x["score"] for x in candidate)
        best_legal = max(int(x["score"]) for x in legal.values())
        score = int(result["score"])
        chosen = next((z for z in candidate if z["selected"]),None)
        tables.append(dict(slot=i, sample=int(result["sample"]), candidates=len(candidate),
                           chose_model_top=chosen["top_estimate"] if chosen else None,
                           score=score, best_listed=best_listed, best_legal=best_legal,
                           lost_outside_candidates=best_legal-best_listed,
                           lost_within_candidates=best_listed-score if chosen else None))
    return data,tables,receipts


if __name__=="__main__":
    candidates,tables,receipts=analyze()
    csv_report(HERE/"candidates.csv",candidates)
    csv_report(HERE/"coverage.csv",tables)
    with (HERE/"tables.json").open("w",encoding="utf8",newline="\n") as f:
        json.dump(receipts,f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(tables)
