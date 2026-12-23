"""Offline audits of the frozen rollouts. Replay only logged native actions, never generated code."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json

from reports.SocialExec_20261220.p64.evaluate import advance, opening
from socialrsi.workspace.paths import digest
from .design import HERE, RUN, read, save_snapshot
from .schedule import tasks
from .seal import ARMS


def load_case(t, arm, frozen):
    game, key = t["benchmark"],t["pair_key"]
    name, = [n for n,v in frozen["versions"].items() if n.startswith(game+"-") and v["arm"]==arm]
    p = RUN/"rollouts"/t["split"]/name/(digest(key.encode())[:14]+".json")
    r = read(p)
    assert (r["pair"],r["game"],r["opening"],r["seat"],r["other"],r["name"],r["split"]) == (
        key,game,t["opening_sha256"],t["evaluated_seat"],t["other_roles"],name,t["split"])
    assert r["sha256"]==frozen["versions"][name]["sha256"]
    assert r["runner"]==frozen["runner"] and r["image"]==frozen["image"]
    assert not r["error"] and r["score"] is not None
    if arm!="r18":
        assert r["details"][0]["native_match"]
    return r


def moves(row):
    return [z["report"]["move"] if "report" in z else z for z in row["details"]]


def native(engine,state,seat,payload):
    move,error,_=engine.parse_action(state,seat,json.dumps(payload))
    assert move and move.payload==payload, error
    return move


def replay(t,row):
    """Re-score on the same adapter without loading workspace files."""
    seat=t["evaluated_seat"]
    stat=Counter()
    with opening(t) as (engine,state):
        for m,d in zip(moves(row), row["details"],strict=True):
            assert engine.current_actor(state)==seat
            visible=engine.seat_view(state,seat).extra_visible
            if "report" in d:
                assert json.loads(json.dumps(visible))==d["visible"]
            move=native(engine,state,seat,m)
            if engine.name=="hanabi":
                stat["plays"]+=m["action_type"]=="PLAY"
                stat["hints"]+=m["action_type"].startswith("REVEAL")
                stat["discards"]+=m["action_type"]=="DISCARD"
                lives=visible["life_tokens"]
                misfires,critical=state.misfires,state.critical_discards
                engine.execute_action(state,move)
                loss=state.misfires-misfires
                stat["own_misfires"]+=loss
                stat["last_life_misfires"]+=loss*(lives==1)
                stat["own_critical_discards"]+=(state.critical_discards-critical)*(m["action_type"]=="DISCARD")
                if not engine.is_terminal(state):
                    engine.advance_non_evaluated(state,None)
            else:
                advance(engine,state,move)
                if engine.name=="rhs" and "report" in d:
                    truth=state.history[-1]
                    other=truth["opp_choice"]
                    assert other==d["outcome"]["other"] and truth["eval_payoff"]==d["outcome"]["payoff"]
                    e=d["report"]["evidence"]
                    p=e["p0"]
                    if p!=.5:
                        pred=int(p<.5)
                        stat["non_tied"]+=1
                        stat["correct"]+=pred==other
                        stat["deflected_when_correct"]+=int(pred==other and truth["eval_payoff"]<0)
                    stat["p0_brier_sum"]+=(p-int(other==0))**2
        assert engine.is_terminal(state)
        result=engine.score(state)
        assert result["primary_score"]==row["score"] and result["termination_reason"]==row["status"]
        if engine.name=="ct":
            stat["deal"]=int(row["status"]=="deal_accepted")
        if engine.name=="hanabi":
            stat["life_exhausted"]=int(row["status"]=="life_exhausted")
    return dict(stat)


def ct_local(t, base, treated):
    """At the feedback prefix with an identical incoming offer, swap one different reply.
    Only report native terminal scores when no further focal decision would be needed.
    """
    seat=t["evaluated_seat"]
    prefix=[]
    rows=[]
    for i,(u,v) in enumerate(zip(base["details"],treated["details"]),1):
        init,feedback=u["report"]["move"],v["report"]["move"]
        incoming=v["visible"]["incoming_offer_for_me"]
        if init!=feedback and incoming and incoming==u["visible"]["incoming_offer_for_me"]:
            result={}
            for mode,move in (("original",feedback),("swap",init)):
                with opening(t) as (engine,state):
                    for chosen in prefix:
                        advance(engine,state,native(engine,state,seat,chosen))
                    actual=engine.seat_view(state,seat).extra_visible
                    assert json.loads(json.dumps(actual))==v["visible"]
                    advance(engine,state,native(engine,state,seat,move))
                    if engine.is_terminal(state):
                        rec=engine.score(state)
                        result[mode]={"move":move,"score":rec["primary_score"],"end":rec["termination_reason"]}
                        if mode=="original":
                            assert rec["primary_score"]==treated["score"]
                    else:
                        result[mode]={"move":move,"score":None,"end":"continuation"}
            rows.append(dict(pair=t["pair_key"],turn=i,prefix=prefix.copy(),incoming=incoming,**result))
        prefix.append(feedback)
    return rows


def audit_case(t,frozen):
    game,split=t["benchmark"],t["split"]
    arms=(*ARMS,"r18") if split=="screen" else ("initial",)
    data={a:load_case(t,a,frozen) for a in arms}
    swaps=ct_local(t,data["initial"],data["feedback"]) if game=="ct" and split=="screen" else []
    rows=[]
    for arm,row in data.items():
        stat=replay(t,row)
        rows.append(dict(split=split,game=game,pair=row["pair"],arm=arm,name=row["name"],
                         score=row["score"],end=row["status"],decisions=len(row["details"]),
                         moves_sha256=digest(json.dumps(moves(row),sort_keys=True).encode()),**stat))
    return rows,swaps


def main():
    frozen=read(HERE/"sealed.json")
    items=tasks()
    rows=[]
    swaps=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for game in ("ct","hanabi","rhs"):
            for split,games in items.items():
                jobs=[pool.submit(audit_case,t,frozen) for t in games[game]]
                for job in jobs:
                    audited,local=job.result()
                    rows.extend(audited)
                    swaps.extend(local)
                if local or (game=="ct" and split=="screen"):
                    print("CT terminal swaps",[(x["pair"].split("::")[2:4],x["original"]["score"],x["swap"]["score"])
                                               for x in swaps],flush=True)
                print(split,game,len(games[game]),flush=True)
    save_snapshot(HERE/"replay.json",dict(rows=rows,ct_swaps=swaps))
    print(len(rows),"native scores reproduced.",len(swaps),"CT swaps.")


if __name__=="__main__":
    main()
