"""Read-only CT opening diagnostics from saved branches. This file is never used by the controller."""
import csv
import json
from pathlib import Path

from socialrsi.experiments.socialexec_main import native, budget

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]/"SocialExec_20261227/main"


def episode(arm,key):
    return json.loads((budget.ROOT/"episodes"/arm/(key+".json")).read_bytes())["record"]


def opening(key,arm,case,branch):
    direct,record = [episode(group,key) for group in ("program",arm)]
    a,b = direct["turns"][0],record["turns"][0]
    native.require(direct["pair"]==record["pair"]==case["pair_key"] and
                   direct["initial"]==record["initial"] and
                   direct["opening"]==record["opening"]==case["opening_sha256"],"unpaired")
    native.require(a["move"]==b["initial_suggestion"]==json.loads(branch["before"]) and
                   b["move"]==json.loads(branch["after"])!=a["move"] and
                   float(branch["program_score"])==direct["score"] and
                   float(branch["submitted_score"])-direct["score"]==float(branch["delta"]),"branch drift")
    with native.opening(case) as (env,state):
        obs = native.prompt.observation(env,state,case["evaluated_seat"],1)
        native.require(native.sha(native.dump(obs))==a["visible_sha"]==b["visible_sha"],"different state")
        view = obs["state"]
        # Only the evaluated player's own public payoff rules and visible goal are used.
        def gain(move):
            if move["action"]=="withdraw":
                return 0
            chips = move["offer"] if move["action"]=="propose" else view["incoming_offer_for_me"]
            game,i = state.game,state.evaluated_seat_id
            code = type(game).convert_chips(chips,game.bin_max)
            return int(game.utility_function[game.locations[i]][code])-view["own_initial_utility"]
        def response(step):
            events = step["feedback"]
            return events[1]["action"] if len(events)>1 and events[1].get("action") else "ended"
        return dict(key=key,arm=arm,opening=case["opening_sha256"],seat=case["evaluated_seat"],
                    original=native.dump(a["move"]),alternative=native.dump(b["move"]),
                    original_gain_if_agreed=gain(a["move"]),alternative_gain_if_agreed=gain(b["move"]),
                    original_program_p=b["proposal"]["p"] if a["move"]["action"]=="propose" else None,
                    alternative_program_p=b["program_p"] if b["move"]["action"]=="propose" else None,
                    alternative_model_p=(b["prediction"] or {}).get("probability"),
                    calls=b["requests"],tools=sum("tool" in r for r in b["attempts"]),
                    original_reply=response(a),alternative_reply=response(b),
                    original_final=direct["score"],alternative_final=float(branch["submitted_score"]),
                    delta=float(branch["delta"]))


def main():
    provider = native.rows(BASE/"provider.csv")
    conditions = json.loads((BASE/"conditions.json").read_bytes())
    changes = {(r["arm"],r["key"]):r for r in native.rows(BASE/"changes.csv")
               if r["benchmark"]=="ct" and r["turn"]=="1"}
    rows = []
    for group in ("matched","scope"):
        start = len(rows)
        for p in provider:
            arm = ("recheck" if p["recheck"] else "full") if group=="matched" else "scope"
            k = p["key"]
            record = episode(arm,k)
            if group=="matched":
                native.require(p["matched_route"]==p["text_route"] and float(p["matched"])==record["score"],"wrong arm")
            first = record["turns"][:1]
            changed = bool(first and first[0]["move"]!=first[0]["initial_suggestion"])
            native.require(changed==((arm,k) in changes),"missing opening comparison")
            if changed:
                rows.append(dict(group=group,**opening(k,arm,conditions[k],changes[arm,k])))
        subset = rows[start:]
        print(group,"opening changes",len(subset),"raw delta sum",sum(r["delta"] for r in subset))
    with (HERE/"opening_comparisons.csv").open("w",encoding="utf8",newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__=="__main__":
    main()
