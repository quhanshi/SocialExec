"""Post-hoc audit of the CT offers actually displayed. Never feed the replies back to a live agent."""
from collections import defaultdict

from reports.SocialExec_20261220.p60.verify import write
from .analyze import GROUP, verified
from .run import ARMS, HERE, STUDY, check, p, read
from .verify import alternate


def alternatives(batch):
    check(batch in ("ct_repeat_a","ct_repeat_b","ct_dev_a","ct_dev_b"),"Exclude targeted repetitions")
    folder = STUDY / batch
    records = {r["game"]["pair"]:r for r in verified(batch)["records"] if r["game"]["arm"]=="SD"}
    for row in sorted(p.read_jsonl(folder/"episodes.jsonl"),key=lambda x:x["pair_key"]):
        if row["arm"] != ARMS["SD"]:
            continue
        trace = read(folder/row["trace"])
        seat = row["evaluated_seat"]
        events = trace["events"]
        indices = [i for i,e in enumerate(events) if e.get("player")==seat and e["kind"]=="ct_action"]
        steps = records[row["pair_key"]]["detail"]
        for i,t,d in zip(indices,trace["turns"],steps,strict=True):
            v = t["audit"]["deliberation"]["visible_checks"]
            prefix = events[:i]
            displayed = v["shown"]
            chosen_action = t["audit"]["submitted_action"]["payload"]
            higher = []
            if (displayed and chosen_action == {"action":"propose","offer":displayed[0]["holding"]}
                    and d["reply"]=="accept"):
                higher = [x for x in displayed if x["net"] > displayed[0]["net"]]
            # Among ties use the earliest displayed entry. Choose the alternative before its reply.
            candidate = min(higher, key=lambda x:x["net"],default=None)
            # Include every displayed row of the current offer table. No rejection/acceptance labels are
            # available when ranking. An open counteroffer never supplies a terminal value here.
            for rank,c in enumerate(v["shown"],1):
                proposal = {"action":"propose","offer":c["holding"]}
                result = alternate(row,prefix,proposal)
                reply = (result["reply"] or {}).get("outcome")
                chosen = proposal==t["audit"]["submitted_action"]["payload"]
                if chosen:
                    check(reply==d["reply"] and (not result["terminal"] or
                          result["terminal_score"]==row["primary_score"]), "Submitted offer diverged")
                if reply=="accept":
                    check(result["terminal_score"]==c["net"], "Offer payout drift")
                both_accepted = reply=="accept" and d["reply"]=="accept" and d["resolved"]=="propose"
                retry_reply = retry_score = None
                if c is candidate and reply == "propose":
                    further = alternate(row,prefix+[result["action"],result["reply"]],chosen_action)
                    retry_reply = (further["reply"] or {}).get("outcome",further["action"]["outcome"])
                    retry_score = further["terminal_score"]
                yield dict(group=GROUP[batch],item=row["item_id"],seat=seat,other=row["other_roles"],
                           decision=t["turn_idx"],rank=rank,shown_holding=c["holding"],if_accepted=c["net"],
                           supported=c["better"],meets_prior_ask=c["firm"],scenarios=v["scenarios"],
                           selected=chosen,reply=reply,terminal=result["terminal"],score=result["terminal_score"],
                           actual_action=d["resolved"],actual_offer=d["offer"],actual_reply=d["reply"],
                           actual_final=row["primary_score"],
                           higher_also_accepted=both_accepted and c["net"]>row["primary_score"],
                           same_history_delta=c["net"]-row["primary_score"] if both_accepted else None,
                           nearest_higher=c is candidate,revert_reply=retry_reply,revert_score=retry_score)


def next_price(rows):
    """Select on displayed price and rank only. Restrict to accepted top-row proposals for diagnosis."""
    grouped = defaultdict(list)
    for r in rows:
        grouped[r["group"],r["item"],r["seat"],r["other"],r["decision"]].append(r)
    for options in grouped.values():
        top = min(options,key=lambda r:r["rank"])
        if not (top["selected"] and top["reply"]=="accept"):
            continue
        higher = [r for r in options if r["if_accepted"]>top["if_accepted"]]
        if not higher:
            continue
        alt = min(higher,key=lambda r:(r["if_accepted"],r["rank"]))
        check(alt["nearest_higher"] and top["actual_final"]==top["if_accepted"],"Unexpected alternative or price")
        end = alt["score"] if alt["terminal"] else alt["revert_score"]
        yield dict(group=top["group"],item=top["item"],seat=top["seat"],other=top["other"],
                   decision=top["decision"],actual=top["shown_holding"],actual_score=top["actual_final"],
                   supported=top["supported"],scenarios=top["scenarios"],alternative=alt["shown_holding"],
                   rank=alt["rank"],higher_score_if_accepted=alt["if_accepted"],higher_supported=alt["supported"],
                   reply=alt["reply"],terminal_score=alt["score"],
                   local_delta=(alt["score"]-top["actual_final"]) if alt["terminal"] else None,
                   revert_reply=alt["revert_reply"],final_with_reversion=end,
                   delta_with_reversion=end-top["actual_final"] if end is not None else None)


def main():
    batches = ("ct_repeat_a","ct_repeat_b","ct_dev_a","ct_dev_b")
    rows = [r for b in batches for r in alternatives(b)]
    write(HERE/"ct_candidates.csv",rows)
    write(HERE/"ct_tradeoffs.csv",list(next_price(rows)))
    for group in ("ct_repeat","ct_dev"):
        current = [r for r in rows if r["group"]==group]
        print(group,len(current),"listed alternatives",
              sum(r["selected"] for r in current),"selected",
              sum(r["reply"]=="accept" for r in current),"accepted")
        for r in current:
            if r["higher_also_accepted"]:
                print(r["item"],r["seat"],r["decision"],"rank",r["rank"],r["same_history_delta"])


if __name__ == "__main__":
    main()
