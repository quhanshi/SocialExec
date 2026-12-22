"""Offline checks of CT payoffs and Hanabi plays from the acting seat's observation.
Use local frozen P60 trajectories, no model calls or execution of guest commands.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from reports.SocialExec_20261220.p60.verify import (
    STUDY, check, native_action, p, read, sha256_file, ROOT, write,
)
from socialrsi.workspace import ct_offers, domain

OUT = Path(__file__).resolve().parent


def records():
    for stage in (1, 2):
        folder = STUDY / f"stage{stage}"
        manifest = read(folder / "frozen_manifest.json")
        check(manifest == read(folder / "preview_manifest.json") and
              all(sha256_file(ROOT / k) == v for k, v in manifest["hashes"].items()), "Input drift")
        for r in sorted(p.read_jsonl(folder / "episodes.jsonl"), key=lambda x:x["record_key"]):
            yield r, read(folder / r["trace"])


def identity(r, turn):
    return dict(item=r["item_id"], seat=r["evaluated_seat"], other=r["other_roles"],
                arm="S" if r["arm"] == "socialexec" else "A+", decision=turn["turn_idx"])


def ct_revisions(r, trace):
    seat = r["evaluated_seat"]
    for t in trace["turns"]:
        audit = t["audit"]
        review = audit["decision_review"]
        if not review["changed"]:
            continue
        draft = review["draft"]
        final = audit["submitted_action"]["payload"]
        with p.replay(r, trace["events"][:t["round_no"]-1]) as (adapter, state):
            params = adapter.shell_projection(state, seat, t["turn_idx"])["parameters"]
            prices = ct_offers.catalogue(params, adapter.workspace_moves(state,seat), seat)

        def quote(a):
            if a["action"] != "propose":
                return prices[a["action"]]
            return next(price for v, price, *_ in prices["proposals"] if v == a["offer"])

        certain = [a for a in (draft,final) if a["action"] in ("accept","withdraw")]
        threshold = None
        # Two-response illustration only. The real protocol also permits a counteroffer.
        if len(certain) == 1:
            option = final if draft in certain else draft
            if quote(option) > prices["decline"]:
                threshold = (quote(certain[0])-prices["decline"])/(quote(option)-prices["decline"])
        calls = audit.get("bash_audit", [])
        yield dict(**identity(r,t), draft=draft["action"], final=final["action"],
                   draft_if_accepted=quote(draft), final_if_accepted=quote(final),
                   current_accept=prices["accept"], current_withdraw=prices["withdraw"],
                   other_withdraws_after_proposal=prices["decline"], two_reply_break_even=threshold,
                   computation=audit.get("bash_summary",{}).get("task_computation_calls",0),
                   delivered=sum(bool(b.get("result_delivered")) for b in calls),
                   bash=len(calls), comparison=bool(audit.get("action_comparison")),
                   triggers=" ".join(review["triggers"]), model_calls=t["budget"]["model_calls"],
                   review_input=t["call_records"][-1]["input_tokens"],
                   review_output=t["call_records"][-1]["output_tokens"])


def play_check(params, act, p_play):
    """Empty overlap with the playable ranks is conclusive even without card counting."""
    if act["action_type"] != "PLAY":
        return None, None, None
    i = act["card_index"]
    k = params["own_card_knowledge"][i]
    live = params["fireworks"]
    impossible = not any(live[c] in k["plausible_ranks"] for c in k["plausible_colors"])
    check(not impossible or p_play[i]==0, "Inconsistent card support")
    return i, p_play[i], impossible


def hanabi_records(pair):
    r, trace = pair
    seat = r["evaluated_seat"]
    adapter = p.ADAPTERS["hanabi"]()
    state = adapter.initialize(r,seed=r["env_seed"])
    items = []
    try:
        if adapter.current_actor(state) != seat:
            adapter.advance_non_evaluated(state, None)
        for t in trace["turns"]:
            view = adapter.seat_view(state,seat)
            check(adapter.current_actor(state)==seat and view.round_no==t["round_no"] and
                  json.dumps(view.extra_visible,ensure_ascii=False)[:600]==t["visible_evidence_summary"],
                  "Wrong Hanabi turn")
            a = t["audit"]
            draft = a["decision_review"]["draft"]
            final = a["submitted_action"]["payload"]
            params = adapter.shell_projection(state,seat,t["turn_idx"])["parameters"]
            has_play = any(x["action_type"]=="PLAY" for x in (draft,final))
            probs = domain.query("hanabi",params,{})["playable"] if has_play else []
            row = dict(**identity(r,t), lives=params["life_tokens"], changed=draft!=final,
                       has_table=bool(a.get("action_comparison")))
            for tag,act in (("draft",draft),("final",final)):
                index, prob, impossible = play_check(params,act,probs)
                row.update({tag:act["action_type"],tag+"_index":index,tag+"_p_play":prob,
                            tag+"_impossible_by_clues":impossible})
            out = p.branch(adapter,state,native_action(adapter,state,seat,final))
            row["lost_life_own"] = bool(out["focal_miss"])
            if row["final_impossible_by_clues"]:
                check(row["lost_life_own"],"Impossible play succeeded")
            if r["item_id"]=="hanabi_d05" and seat=="P1" and row["arm"]=="S" and t["turn_idx"]==21:
                b = a["bash_audit"][-1]
                receipt = "exit=0\n"+b["stdout"].strip()
                check(b["result_delivered"] and not b["preview_clipped"] and
                      sha256(receipt.encode()).hexdigest()==b["receipt_sha256"] and
                      "play probabilities each slot\n0 0.0" in receipt,"Missing diagnostic receipt")
                check(row["lives"]==1 and row["final_index"]==0 and row["final_impossible_by_clues"]
                      and params["own_card_knowledge"][0]["color"]=="B" and
                      params["own_card_knowledge"][0]["rank"]==4 and params["fireworks"]["B"]==3,
                      "Clue mismatch")
            items.append(row)
        score = adapter.score(state)
        check(score["events"]==trace["events"] and score["primary_score"]==r["primary_score"],
              "Hanabi replay diverged")
    finally:
        adapter.close_state(state)
    return items


def main():
    inputs = [(r,t) for r,t in records() if r["benchmark"]!="rhs"]
    ct = [row for r,t in inputs if r["benchmark"]=="ct" for row in ct_revisions(r,t)]
    check(len(ct)==14, "CT coverage")
    write(OUT/"ct_revisions.csv",ct)
    print("Verified",len(ct),"CT revisions",flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        games = list(pool.map(hanabi_records, ((r,t) for r,t in inputs if r["benchmark"]=="hanabi")))
    hands = [item for game in games for item in game]
    check(len(games)==24 and len(hands)==854,"Hanabi coverage")
    write(OUT/"hanabi_decisions.csv",hands)
    print("Replayed",len(games),"Hanabi games,",len(hands),"decisions")


if __name__=="__main__":
    main()
