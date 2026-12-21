"""Offline Hanabi action-response checks from the exact visible opening. Never queried by the model."""
import argparse
from collections import Counter
import json

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.workspace import domain
from .run import CASES, ROOT, HERE, folder, p, read, check, sha


def visible_risks(view):
    """Uniform unseen draws with hints, no inference from a partner's strategy."""
    c=view.extra_visible
    stats=domain.query("hanabi",c,dict(all_slots=True))
    discard=Counter((x["color"],x["rank"]) for x in c["discard_pile"])
    fw=c["fireworks"]
    risks={}
    for group in stats["groups"]:
        probs=group["probability"]
        critical=0
        for key,probability in probs.items():
            color,rank=key[0],int(key[1:])
            if rank>=fw[color] and c["rank_copies"][rank]-discard[color,rank]==1:
                critical+=probability
        for slot in group["slots"]:
            risks[slot]=round(critical,7)
    return dict(playable_partner_slots=[i for i,x in enumerate(c["partner_hand"])
                                        if fw[x["color"]]==x["rank"]],
                playable=stats["playable"],critical_discard=[risks[i] for i in range(len(risks))])


def replay_moves(name):
    root=folder(name)
    m=read(root/"frozen_manifest.json")
    verified=read(root/"verified.json")
    check(name in ("d06","d07") and verified["manifest_sha256"]==sha(root/"frozen_manifest.json"),"verified case")
    label=CASES[name]
    prefix=p.load_prefix(label,ROOT/"runs",m["upstream"],prior_views=True)
    check(prefix.metadata()==m["extra"]["cases"][label],"different opening")
    initial=prefix.visible.view
    seat=initial.seat_name
    observed={}
    hashes={x["key"]:x["trace_sha256"] for x in verified["runs"]}
    for entry in p.read_jsonl(root/"episodes.jsonl"):
        path=root/entry["trace"]
        check(sha(path)==hashes[entry["record_key"]],"trace drift")
        t=read(path)["turns"][0]
        if t["outcome"]:
            observed[entry["arm_alias"]]=t["outcome"]
    actions=initial.extra_visible["legal_moves"]
    risks=visible_risks(initial)
    results=[]
    for choice in actions:
        with p.replay(prefix.source,prefix.history) as (adapter,state):
            check(adapter.seat_view(state,seat)==initial,"branch changed before move")
            act,err,_=adapter.parse_action(state,seat,json.dumps(choice))
            check(act is not None,err)
            outcome=p.branch(adapter,state,act)
            actual=[k for k,v in observed.items() if v["action"]["move"]==choice]
            check(all(observed[k]==outcome for k in actual),"recorded response mismatch")
            reply=outcome["reply"] or {}
            results.append(dict(case=name,move=json.dumps(choice,sort_keys=True,separators=(",",":")),
                kind=choice["action_type"],hint=int(choice["action_type"].startswith("REVEAL_")),selected=" ".join(actual),
                focal_miss=int(outcome["focal_miss"]),
                reply=json.dumps(reply.get("move"),sort_keys=True,separators=(",",":")),
                partner_miss=int(bool(outcome["partner_miss"])),life_delta=outcome["life_delta"],
                critical=outcome["critical_discards"],info_delta=outcome["info_delta"],
                points=outcome["focal_points"]+(outcome["partner_points"] or 0)))
    check(sum(len(x["selected"].split()) for x in results)==len(observed),"not all observed moves covered")
    return results,risks


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=("d06","d07"),required=True)
    name=parser.parse_args().case
    rows,risks=replay_moves(name)
    print(name, Counter((r["partner_miss"],r["points"],r["critical"]) for r in rows if r["hint"]))
    (HERE/name).mkdir(exist_ok=True)
    csv_report(HERE/name/"hint_replies.csv",[x for x in rows if x["hint"]])
    csv_report(HERE/name/"all_replies.csv",rows)
    p.save_snapshot(HERE/name/"visible_risks.json",risks)
    print(risks)


if __name__=="__main__":
    main()
