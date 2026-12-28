"""Replay actions and recompute what a teammate can deduce. Never call a model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys

from reports.SocialExec_20261220.p66.hanabi import enables, identities
from socialrsi.experiments.socialexec_loop import plan, prompt, ledger
from socialrsi.experiments.socialexec_loop.plan import require, sha, dump
from socialrsi.experiments.socialexec_study import games
from .fallback import pure
from .draft import TARGET
from .panel import panel, TEST, reference
from .analyse import save


def diagnostic(job,name,r,*,discard=None,opening=None):
    seq=r["rows"] if "rows" in r else r["turns"]
    seat=job.data.evaluated_seat
    raw=dict(turns=len(seq),plays=0,success=0,discards=0,hints=0,enabling=0,
             responded=0,partner_played=0,partner_succeeded=0)
    if "turns" in r:
        raw.update(base_safe=0,skipped_safe=0,base_first_unsafe=0,avoided_first=0,
                   separate_play=0,separate_play_score=0,separate_play_misfire=0)
    with (opening or games.opening)(job.data) as (game,state):
        for i,t in enumerate(seq,1):
            obs=prompt.observation(game,state,seat,i)
            require(sha(dump(obs))==t.get("observation",t.get("observation_sha256")),"public observation drift")
            action=t["move"]
            games.advance(game,state,seat,action)
            feedback=game.workspace_moves(state,seat)[len(obs["history"]):]
            require(feedback[0]["move"]==action and feedback[0]["player"]==seat,"wrong actor")
            if "base" in t:
                view=obs["state"]
                base=t["base"]["move"]
                certain={idx for idx,mask in enumerate(view["own_card_knowledge"])
                         if all(view["fireworks"][c]==rank for c,rank in identities(mask))}
                if base["action_type"]=="PLAY" and base["card_index"] in certain:
                    raw["base_safe"]+=1
                    raw["skipped_safe"]+=int(action["action_type"]!="PLAY")
                if (base["action_type"]=="PLAY" and not certain
                        and view["information_tokens"]==8 and base==view["legal_moves"][0]):
                    raw["base_first_unsafe"]+=1
                    raw["avoided_first"]+=int(action!=base)
                if base!=action and action["action_type"]=="PLAY":
                    raw["separate_play"]+=1
                    raw["separate_play_score"]+=int(not feedback[0]["misfire"])
                    raw["separate_play_misfire"]+=int(feedback[0]["misfire"])
            if action["action_type"]=="PLAY":
                raw["plays"]+=1
                raw["success"]+=int(not feedback[0]["misfire"])
            elif action["action_type"]=="DISCARD":
                raw["discards"]+=1
                if discard is not None:
                    # Only the discard pile visible after the actual action. The partner
                    # may have appended another card immediately after the focal seat.
                    before=obs["state"]["discard_pile"]
                    after=game.seat_view(state,seat).extra_visible["discard_pile"]
                    require(not game.face_values and len(after)>len(before) and
                            after[:len(before)]==before,"unexpected public discard order")
                    discard(obs["state"],action,after[len(before)])
            else:
                raw["hints"]+=1
                raw["enabling"]+=int(enables(obs["state"],action))
                if len(feedback)>1:
                    raw["responded"]+=1
                    if feedback[1]["move"]["action_type"]=="PLAY":
                        raw["partner_played"]+=1
                        raw["partner_succeeded"]+=int(not feedback[1]["misfire"])
        require(game.is_terminal(state) and game.score(state)["primary_score"]==r["score"],"score drift")
    return dict(id=job.scenario,partner=job.spec["partner"],seat=seat,method=name,score=r["score"],**raw)


def run(controls):
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    data=[]
    if controls:
        records=pure()
        for k,r in json.loads((TARGET/"fallback.json").read_text(encoding="utf8"))["records"].items():
            records["hint_if_stuck/"+k]=r
    else:
        with closing(ledger.open_db(TARGET,True)) as db,closing(ledger.open_db(reference.TARGET,True)) as old:
            records={key:json.loads(v) for key,v in db.execute("SELECT scenario,payload FROM done")}
            require(len(records)==3*len(TEST),"unfinished")
            for k in TEST:
                records["P80_Auto/"+k]=json.loads(old.execute(
                    "SELECT payload FROM done WHERE scenario=?",(k,)).fetchone()[0])["H"]
    for key,r in sorted(records.items()):
        name,k=key.split("/")
        if r["score"] is not None:
            data.append((jobs[k],name,r))
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(lambda args:diagnostic(*args),data))
    save("hints_pure.csv" if controls else "hints_model.csv",rows)
    for m in sorted({row["method"] for row in rows}):
        subset=[r for r in rows if r["method"]==m]
        print(m,len(subset),{f:sum(r[f] for r in subset) for f in list(rows[0])[5:]})


if __name__=="__main__":
    run("--controls" in sys.argv)
