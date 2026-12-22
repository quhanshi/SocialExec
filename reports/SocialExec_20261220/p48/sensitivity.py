"""Post-hoc valuation diagnostics only. Do not expose the native replies to either arm."""
from collections import defaultdict
from math import isclose
import json

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.workspace import domain
from .candidates import analyze
from .run import HERE, LABEL, ROOT, check, read, folder, p


def visible_estimates(row, view, prior_offers):
    """Uses only the seat's own view, public history and the probabilities from its program."""
    holding=json.loads(row["offer"])
    value,=domain.query("ct",view,{"holdings":[holding]})["rows"]
    gross=value["gain"]
    n=view["actions_elapsed"]
    fee=view["rules"]["action_cost"]
    check(n+3 < view["max_actions"] and fee==1, "not a mid-game offer")
    if row["action"]=="withdraw":
        check(holding==view["own_initial_chips"],"withdraw binding")
        expected=-(n+1)
    elif row["action"]=="accept":
        check(holding==view["incoming_offer_for_me"], "accept binding")
        expected=gross-(n+1)
    else:
        check(row["action"]=="propose" and holding not in (view["own_initial_chips"],view["incoming_offer_for_me"]),
              "noncanonical offer")
        accept,withdraw,counter=(row[k] or 0 for k in ("prob_accept","prob_withdraw","prob_counter"))
        check(isclose(accept+withdraw+counter,1,abs_tol=1e-8),"probability mass")
        # A concrete sensitivity case, not a forecast: after a counteroffer, withdraw on our next move.
        expected=accept*(gross-(n+2)) - withdraw*(n+2) - counter*(n+3)
    return dict(repeated=int(row["action"]=="propose" and row["offer"] in prior_offers),
                own_gain_if_agreed=gross, fixed_probability_score=expected)


def compare(candidates=None):
    if candidates is None:
        candidates,_,_=analyze()
    m=read(folder(1)/"frozen_manifest.json")
    prefix=p.load_prefix(LABEL,ROOT/"runs",m["upstream"],prior_views=True)
    snapshot=p.SEATS["ct"]().shell_projection(prefix.visible,"P0",2)["parameters"]
    prior={json.dumps(x["offer_for_actor"],separators=(",",":")) for x in prefix.history
           if x["player"]=="P0" and x["outcome"]=="propose"}
    grouped=defaultdict(list)
    for row in candidates:
        estimates=visible_estimates(row,snapshot,prior)
        check(row["stated_value_for_reply"] is not None,"unlisted reply cannot be revalued")
        grouped[row["sample"]].append(dict(**row,**estimates))
    diagnostics=[]
    for number, table in grouped.items():
        for key in ("model_mean","fixed_probability_score","stated_value_for_reply","score"):
            top=max(r[key] for r in table)
            selected=[r for r in table if isclose(r[key],top,abs_tol=1e-8)]
            diagnostics.append(dict(sample=number,ranking=key,top_count=len(selected),value=top,
                                    top_offers=" | ".join(r["offer"] for r in selected),
                                    realized_min=min(r["score"] for r in selected),
                                    realized_max=max(r["score"] for r in selected)))
    return [r for group in grouped.values() for r in group],diagnostics


if __name__=="__main__":
    data,tests=compare()
    csv_report(HERE/"valuations.csv",data)
    csv_report(HERE/"sensitivity.csv",tests)
    print([(r["sample"],r["ranking"],r["value"],r["realized_min"],r["realized_max"]) for r in tests])
