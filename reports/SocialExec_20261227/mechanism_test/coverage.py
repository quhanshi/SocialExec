"""Post hoc coverage. Never send a hidden hand, a payoff or a counterfactual label to a program."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from .common import n, PANEL, records, done, require, json, sha, dump, write_csv
from .warn import checker, KEYS, inspect

def classify(agent,view):
    n.prompt.public_only(view)
    source="import seat,json\nv=json.loads("+repr(dump(view))+")\n"
    source+="print(json.dumps([bool(seat.Rules().check_candidate(v,m)) for m in v['legal_moves']]))"
    return json.loads(inspect(agent,source))

def score_after_proposals(state,moves,flags,chosen,actual):
    # Evaluator only. HLE uses zero-based card ranks. No lookahead is needed.
    old=state.snapshot["offline_truth"]
    hand=old["true_hands"][state.evaluated_seat_id]
    out=Counter(turns=1,legal=len(moves))
    require(moves.count(chosen)==1,"original move")
    for m,a in zip(moves,flags,strict=True):
        if m["action_type"]!="PLAY":
            out["other_flags"]+=int(a)
            continue
        c=hand[m["card_index"]]
        fails=int(c["rank"])!=int(old["fireworks"][c["color"]])
        out.update(plays=1,bad=int(fails),flags=int(a),wrong=int(a and not fails))
        if m==chosen:
            require(bool(actual)==fails,"misfire label mismatch")
            out.update(chosen=1,misfire=int(fails),intercepted=int(a and fails),false_alarm=int(a and not fails))
    return out

def main():
    n.plan.check_images()
    files=checker()
    base=records("Delegated")
    sources={"Delegated":base,"EveryTurn":records("EveryTurn"),
             "Program":{k:json.loads((n.RUN/f"pure/{k}.json").read_bytes()) for k in KEYS},
             "Skill":done("skill"),"Reviewed":{**base,**done("warning")}}
    def run(item):
        arm,k=item
        r=PANEL[k]
        record=sources[arm][k]
        seat=r["evaluated_seat"]
        require((record["pair"],record["opening"])==(r["pair_key"],r["opening_sha256"]),"pair mismatch")
        total=Counter()
        with n.opening(r) as (game,state),n.Policy(files) as program:
            for t in record["turns"]:
                obs=n.prompt.observation(game,state,seat,t["turn"])
                require(sha(dump(obs))==t["visible_sha"],"visible state drift")
                view=obs["state"]
                flags=classify(program,view)
                total.update(score_after_proposals(state,view["legal_moves"],flags,t["move"],t["feedback"][0]["misfire"]))
                n.games.advance(game,state,seat,t["move"])
                require(game.workspace_moves(state,seat)==obs["history"]+t["feedback"],"feedback drift")
            require(game.is_terminal(state) and game.score(state)["primary_score"]==record["score"],"invalid trajectory")
        return arm,k,total
    items=[(g,k) for g,d in sources.items() for k in KEYS if k in d]
    rows=[]
    totals={g:Counter() for g in sources}
    with ThreadPoolExecutor(4) as pool:
        for arm,k,c in pool.map(run,items):
            rows.append(dict(group=arm,key=k,**c))
            totals[arm].update(c)
            if len(rows)%12==0:print(len(rows),"/",len(items),flush=True)
    write_csv("coverage_by_game.csv",rows)
    write_csv("coverage.csv",[dict(group=arm,n=sum(r["group"]==arm for r in rows),**c) for arm,c in totals.items()])
    for arm,c in totals.items():print(arm,c)
if __name__=="__main__":main()
