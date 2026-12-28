"""Read existing logs and replay only recorded actions. No model calls or policy installation."""
import csv
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from socialrsi.experiments.socialexec_loop_hanabi.guest.public_play import PublicPlay
from ..paired_auto.control import loop_events
from ..paired_native import native as n

HERE = Path(__file__).resolve().parent
PANEL = n.panel()
SOURCES = {"EveryTurn": n.RUN/"galaxy", "Delegated": Path("runs/paired_auto_20261227")}


def records(group):
    path = (SOURCES[group]/"loop.sqlite3").resolve().as_uri()
    with closing(sqlite3.connect(path+"?mode=ro", uri=True)) as db:
        result = {k: json.loads(t) for k,t in db.execute("SELECT scenario,payload FROM done")}
    n.require(result.keys() == PANEL.keys(), "incomplete panel")
    return result


def save(name, rows):
    with (HERE/name).open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def usage(data):
    path = (SOURCES["Delegated"]/"loop.sqlite3").resolve().as_uri()
    kinds = {}
    with closing(sqlite3.connect(path+"?mode=ro", uri=True)) as db:
        for k, game in sorted(data.items()):
            bench = PANEL[k]["benchmark"]
            for t in game["turns"]:
                if not t["reasons"]:
                    continue
                reason = "+".join(t["reasons"])
                totals = kinds.setdefault((bench,reason), dict(game=bench,reason=reason,turns=0,
                                          requests=0,input_tokens=0,output_tokens=0,usd=Decimal(0)))
                totals["turns"] += 1
                replies = db.execute("SELECT ni,no,usd FROM req WHERE scenario LIKE ? AND turn=? AND state='ok'",
                                     ("online/"+k+"/%", t["turn"])).fetchall()
                n.require(len(replies)==len(t["attempts"]), "missing billing record")
                for ni,no,cost in replies:
                    totals["requests"] += 1
                    totals["input_tokens"] += ni
                    totals["output_tokens"] += no
                    totals["usd"] += Decimal(cost)
    return [kinds[k] for k in sorted(kinds)]


def features(agent, view, move):
    # Consult the frozen initial model-written code, including for manual actions.
    # The only input to these two helpers is the pre-action view and the proposed move.
    code = "import seat,json\nv,a=json.loads("+repr(n.dump([view,move]))+")\n" + """
r=seat.Rules()
kind=a['action_type']
chance=r._play_prob(v,a['card_index']) if kind=='PLAY' else None
hint=r._hint_score(v,a) if kind.startswith('REVEAL_') else None
print(json.dumps([chance,hint],allow_nan=False))
"""
    out = agent.guest.run_code(code,timeout_s=9)
    n.require(out.get("ok") and not out.get("truncated"),"feature extraction failed")
    return json.loads(out["stdout"])


def hanabi(job):
    group, k, d = job
    r = PANEL[k]
    seat = r["evaluated_seat"]
    n.require((d["pair"],d["opening"]) == (r["pair_key"],r["opening_sha256"]), "wrong opening")
    old = PublicPlay()
    results = []
    files = n.bundle(n.HAN)
    n.require(n.sha(files["rules.py"])==d["initial"],"initial policy drift")
    buckets = {}
    with n.opening(r) as (game,state), n.Policy(files) as agent:
        for i,t in enumerate(d["turns"],1):
            obs = n.prompt.observation(game,state,seat,i)
            n.require(t["turn"]==i and n.sha(n.dump(obs))==t["visible_sha"],"observation drift")
            v, move = obs["state"], t["move"]
            check = old.prepare(v)
            flag = move["action_type"]=="PLAY" and move["card_index"] in check["impossible"]
            stats = loop_events.evidence("hanabi",obs["history"],seat)
            current = loop_events.probability("hanabi",stats,move,{})
            previous = old.commit(move)
            chance, hint = features(agent,v,move)
            bucket = (move["action_type"],hint)
            count, hits = buckets.get(bucket,(0,0))
            by_feature = (hits+1)/(count+2)
            n.games.advance(game,state,seat,move)
            n.require(game.workspace_moves(state,seat)==obs["history"]+t["feedback"],"feedback drift")
            y = loop_events.outcome("hanabi",t["feedback"])
            n.require(y==t["actual"],"wrong reply")
            old.observe(y)
            if y is not None:
                buckets[bucket] = (count+1,hits+y)
            watch = t.get("watch",{}).get("active")
            n.require(watch is None or abs(watch-current)<1e-10,"current forecast mismatch")
            results.append(dict(group=group,key=k,unit=r["item_id"],partner=r["other_roles"],turn=i,
                program=int(t.get("program",False)),watch=int(watch is not None),
                action=move["action_type"],lives=v["life_tokens"],flag=int(flag),
                misfire=int(t["feedback"][0]["misfire"]),reply=y,current=current,public=previous,
                model_chance=chance,hint=hint,by_feature=by_feature))
        n.require(game.is_terminal(state),"not terminal")
        raw = game.score(state)
        n.require((raw["primary_score"],raw["termination_reason"])==(d["score"],d["termination"]),"score drift")
    return results


def rhs(data):
    out = []
    for k in ("rhs01","rhs02"):
        r, d = PANEL[k], data[k]
        n.require((d["pair"],d["opening"])==(r["pair_key"],r["opening_sha256"]), "wrong opening")
        history = []
        for t in d["turns"]:
            e = loop_events.evidence("rhs",history,r["evaluated_seat"])
            p = t["proposal"]["p"]
            y = t["feedback"][0]["opponent_choice"]
            n.require(t["watch"]["active"]==p and t["actual"]==y,"forecast mismatch")
            out.append(dict(key=k,seat=r["evaluated_seat"],partner=r["other_roles"],turn=t["turn"],
                current=p,static=e["static"],split=e["p"],actual=y,
                suggested=t["suggestion"]["action"],action=t["move"]["action"]))
            history.extend(t["feedback"])
        n.require(len(history)==50, "incomplete")
    return out


def main():
    n.plan.check_images()
    data = {g:records(g) for g in SOURCES}
    save("rhs.csv",rhs(data["Delegated"]))
    save("usage.csv",usage(data["Delegated"]))
    jobs = [(g,k,records_[k]) for g,records_ in data.items()
            for k,r in PANEL.items() if r["benchmark"]=="hanabi"]
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for j,rows in enumerate(pool.map(hanabi,jobs),1):
            results.extend(rows)
            if j%8==0:
                print(j,"games replayed",len(results),"turns",flush=True)
    save("hanabi.csv",results)


if __name__=="__main__":
    main()
