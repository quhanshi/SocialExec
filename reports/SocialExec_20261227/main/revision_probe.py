"""Analyze saved forecast handoffs. Use commit debd350 for the original prompt injection."""
import argparse
from collections import Counter
import json

from socialrsi.experiments.socialexec_main import batch, budget, native
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.runtime.versions import Workspace
from .audit import export

dump, sha, require = native.dump, native.sha, native.require


def panel():
    rows = {}
    for key, case in batch.choose("all", "paid").items():
        rec = json.loads((budget.ROOT/"episodes/full"/(key+".json")).read_bytes())["record"]
        require(rec["pair"] == case["pair_key"] and all(
            t["version"] == t["version_before"] and not t["shadow"] for t in rec["turns"]),
            "not an unchanged prefix")
        for step in rec["turns"]:
            if 9 <= step["turn"] <= 25 and "forecast" in step["reasons"]:
                rows[key] = (case, rec, step["turn"]-1)
                break
    require(Counter(c["benchmark"] for c,_,_ in rows.values()) == {"rhs":47, "hanabi":2}, "panel drift")
    return rows


def observations(case, rec):
    frames = []
    seat = case["evaluated_seat"]
    with native.opening(case) as (env, state):
        for step in rec["turns"]:
            obs = native.prompt.observation(env, state, seat, step["turn"])
            require(sha(dump(obs)) == step["visible_sha"], "visible input changed")
            frames.append(obs)
            native.games.advance(env, state, seat, step["move"])
            feedback = env.workspace_moves(state, seat)[len(obs["history"]):]
            require(feedback == step["feedback"] and native.decision.new_feedback(case["benchmark"],feedback)
                    == step["actual"], "feedback changed")
        require(env.is_terminal(state) and env.score(state)["primary_score"] == rec["score"], "score drift")
    return frames


def compare(game, files, source, frames, steps, index):
    """Evaluation only. Exclude the fork itself and condition on the same realized action."""
    data = {}
    opts = dict(after_move=native.AFTER_MOVE[game])
    checker = Workspace(game,files,{},**opts)
    for part, cut in (("prior",slice(0,index)), ("later",slice(index+1,None))):
        checker.observations = frames[cut]
        with Policy(game,files,**opts) as old, Policy(game,{**files,"rules.py":source},**opts) as new:
            result = checker._compare(frames[0]["state"], old, new, steps[cut], 50)
        data[part] = dict(**result["replay"], errors=result["failures"], disagreements=result["action_disagreements"])
        require(data[part]["total"] + data[part]["errors"] == len(steps[cut]), "coverage")
    return data


def effects(rows):
    """Estimate actual accepted changes separately from all counterfactual previews."""
    from socialrsi.experiments.socialexec_study.statistics import clustered
    for game in sorted({r["game"] for r in rows}):
        source = [r for r in rows if r["game"]==game]
        for name in ("adopted","rejected","all_candidates","as_chosen"):
            for period in ("prior","later"):
                group = [r for r in source if name=="as_chosen" or
                         (r["candidate"] and (name=="all_candidates" or r["adopted"]==(name=="adopted")))]
                if not group:
                    continue
                diffs = []
                compared = errors = changes = 0
                for r in group:
                    if name=="as_chosen" and not r["adopted"]:
                        diffs.append((r["opening"],0.))
                        continue
                    errors += r[period+"_errors"]
                    changes += r[period+"_disagreements"]
                    if r[period+"_eligible"]:
                        d = r[period+"_other_brier"]-r[period+"_current_brier"]
                        compared += r[period+"_eligible"]
                        diffs.append((r["opening"],d))
                stat = clustered(diffs)
                low,high = stat["bootstrap95"] or [None,None]
                yield dict(game=game,group=name,period=period,conditions=len(group),scored=len(diffs),
                           openings=stat["openings"],paired_forecasts=compared,failures=errors,
                           action_changes=changes,improved=sum(d<0 for _,d in diffs),worse=sum(d>0 for _,d in diffs),
                           brier_delta=stat["mean"],low95=low,high95=high)


def report(arm):
    rows = []
    for key in panel():
        r = json.loads((budget.ROOT/arm/(key+".json")).read_bytes())
        attempts = r.pop("attempts")
        row = {k:v for k,v in r.items() if k not in ("prior","later")}
        row.update(key=key,requests=len(attempts),tools=" ".join(a["tool"] for a in attempts if "tool" in a),
                   failures=sum(bool(a.get("failed")) for a in attempts))
        for part in ("prior","later"):
            row.update({part+"_"+k:v for k,v in r.get(part,{}).items()})
        rows.append(row)
    export(arm+".csv",rows)
    export(arm+"_effects.csv",list(effects(rows)))
    print("tools",Counter(r["tools"] for r in rows))
    print("accepted previews, adopted, shadow",*(sum(r[k] for r in rows) for k in ("preview","adopted","shadow")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("score",), help="Recompute scores from archived decisions")
    parser.add_argument("--preview", action="store_true", help="Analyze the archived preview arm")
    args = parser.parse_args()
    report("preview" if args.preview else "revision")
