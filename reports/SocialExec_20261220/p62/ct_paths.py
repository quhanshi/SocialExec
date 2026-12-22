"""Exploratory CT contrasts on the original 12 and additional 8 conditions only.

Start at the identical initial history. Use the first two-stage plan actually shown
to R17. Compare (i) asking then conceding once, (ii) offering the concession now
and (iii) asking, then taking the best certain close. Close any remaining open
negotiation by the current visible accept/withdraw prices. No gateway, no choice
based on revealed reply quality, no online feedback.
"""
import argparse
from statistics import mean

from reports.SocialExec_20261220.p60.verify import write
from socialrsi.experiments.social_review import native_action
from socialrsi.workspace import ct_offers
from .analyze import GROUP, verified
from .run import HERE, STUDY, check, p, read
from .verify import opening


def path(row, proposals):
    seat = row["evaluated_seat"]
    with opening(row) as (engine,state):
        order,prices = [],[]
        for offer in proposals:
            action = native_action(engine,state,seat,{"action":"propose","offer":offer})
            before = len(state.events)
            out = p.branch(engine,state,action)
            order.extend(e["outcome"] for e in state.events[before:] if e["kind"]=="ct_action")
            if out["terminal"]:
                return out["terminal_score"]," ".join(order)
            params = engine.shell_projection(state,seat,len(prices)+2)["parameters"]
            visible = ct_offers.catalogue(params,engine.workspace_moves(state,seat),seat)
            prices.append(max((value,move) for move in ("accept","withdraw")
                              if (value:=visible.get(move)) is not None))
        value,close = prices[-1]
        final = p.branch(engine,state,native_action(engine,state,seat,{"action":close}))
        check(final["terminal"] and final["terminal_score"]==value, "Unexpected deterministic closure")
        return value," ".join([*order,close])


def reprice(batch):
    check(batch in ("ct_repeat_a","ct_repeat_b","ct_dev_a","ct_dev_b"),"Exclude targeted repeats")
    verified(batch)
    folder = STUDY/batch
    for row in sorted(p.read_jsonl(folder/"episodes.jsonl"),key=lambda r:r["pair_key"]):
        if row["arm"]!="socialexec_domain":
            continue
        trace = read(folder/row["trace"])
        initial = trace["turns"][0]["audit"]["deliberation"]["visible_checks"]
        plans = initial.get("plans",[])
        rec = dict(group=GROUP[batch],item=row["item_id"],seat=row["evaluated_seat"],other=row["other_roles"],
                   r17=row["primary_score"],options=len(plans),first=None,backup=None,need_counter=None,
                   ask_then_concede=None,ask_line=None,direct=None,direct_line=None,
                   ask_then_close=None,close_line=None,vs_direct=None,vs_close=None)
        if plans:
            plan = plans[0]
            first,second = plan["first"],plan["backup"]
            both,line = path(row,[first,second])
            direct,dline = path(row,[second])
            close,cline = path(row,[first])
            check(line.split()[:2]==cline.split()[:2],"Opposing reply changed on the same history")
            rec.update(first=first,backup=second,need_counter=plan["need_counter"],
                       ask_then_concede=both,ask_line=line,direct=direct,direct_line=dline,
                       ask_then_close=close,close_line=cline,vs_direct=both-direct,vs_close=both-close)
        yield rec


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--original-only",action="store_true")
    args = cli.parse_args()
    names = ["ct_repeat_a","ct_repeat_b"]
    if not args.original_only:
        names += ["ct_dev_a","ct_dev_b"]
    rows = [r for b in names for r in reprice(b)]
    check(len(rows)==len({(r["item"],r["seat"],r["other"]) for r in rows}),"Duplicate condition")
    for g in dict.fromkeys(r["group"] for r in rows):
        usable = [r for r in rows if r["group"]==g and r["options"]]
        for measure in ("vs_direct","vs_close"):
            differences = [r[measure] for r in usable]
            print(g,measure,len(usable),round(mean(differences),2) if differences else None,
                  "gain/tie/loss",sum(x>0 for x in differences),differences.count(0),sum(x<0 for x in differences))
    if not args.original_only:
        write(HERE/"ct_paths.csv",rows)


if __name__ == "__main__":
    main()
