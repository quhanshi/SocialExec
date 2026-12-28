"""Reorder candidates on the same public histories. No action is sent back to the environment."""
from collections import Counter
from .rhs_check import TRACE, inspect
from .check import n, json, PANEL, records, ThreadPoolExecutor, save

MENU = """
import json
from dataclasses import replace
evaluate = seat._evaluate
def reverse_menu(cls, frame, questions, limit):
    swapped = replace(frame, actions=tuple(reversed(frame.actions)))
    return evaluate(cls, swapped, questions, limit)

def pair(opening, obs):
    ret = []
    for f in (evaluate, reverse_menu):
        seat._evaluate = f
        usage.clear()
        ret.append([seat.compute(opening, obs)["action"], int(bool(usage))])
    return ret
"""


def frames(k, record):
    r = PANEL[k]
    seat = r["evaluated_seat"]
    views = []
    with n.opening(r) as (game, state):
        for t in record["turns"]:
            obs = n.prompt.observation(game,state,seat,t["turn"])
            n.require(n.sha(n.dump(obs))==t["visible_sha"],"visible information changed")
            views.append(obs)
            n.games.advance(game,state,seat,t["move"])
        n.require(game.score(state)["primary_score"]==record["score"],"score mismatch")
    return views


def main():
    n.plan.check_images()
    data = records("Delegated")
    views = {k:frames(k,data[k]) for k in ("rhs01","rhs02")}

    def run(folder):
        files = n.bundle(n.RUN/"candidates"/"rhs"/folder.name)
        counts = Counter()
        for f in folder.glob("*.json"):
            record = json.loads(f.read_bytes())
            n.require(record["initial"]==n.sha(files["rules.py"]),"different policy")
            counts.update(t["suggestion"]["action"] for t in record["turns"])
        n.require(counts.total()==600,"missing selection data")
        rows = []
        with n.Policy(files) as agent:
            inspect(agent, TRACE+MENU)
            for k, observations in views.items():
                inspect(agent,"start=json.loads("+repr(n.dump(observations[0]["state"]))+")")
                for i in range(0,len(observations),5):
                    cmd = "batch=json.loads("+repr(n.dump(observations[i:i+5]))+")\n"
                    values = json.loads(inspect(agent,cmd+"print(json.dumps([pair(start,o) for o in batch]))"))
                    if folder.name=="C_brief":
                        n.require([v[0][0] for v in values]==
                                  [t["suggestion"]["action"] for t in data[k]["turns"][i:i+5]],"different action")
                    rows.extend(values)
        n.require(len(rows)==100,"incomplete comparison")
        return dict(candidate=folder.name,screen_zero=counts[0],screen_one=counts[1],
                    states=len(rows),changed=sum(a[0]!=b[0] for a,b in rows),
                    normal_fallback=sum(a[1] for a,b in rows),reversed_fallback=sum(b[1] for a,b in rows))

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(run,sorted((n.RUN/"screen"/"rhs").iterdir())))
    save("menu.csv",rows)
    for row in rows:
        print(row)


if __name__=="__main__":
    main()
