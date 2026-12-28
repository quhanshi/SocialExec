"""Post-hoc accounting only. The server and the policy never see these scores."""
from statistics import fmean
import argparse

from .inputs import cohort, gain, panel
from .playout import choices, route
from .results import export
from .study import ARMS, ROOT, dump, load, native, require


def events(tag,arms):
    cases = panel()
    packets = cohort("primary" if tag=="live" else tag)
    rows = []
    for k,options in choices(tag,arms).items():
        case = cases[k][0]
        packet = packets[k]
        data = packet["data"]
        with native.opening(case) as (env,state):
            obs = native.prompt.observation(env,state,case["evaluated_seat"],1)
            view = obs["state"]
            require(view==data["view"] and obs["history"]==data["history"],"pre-action evidence drift")
            for arm,move in options.items():
                trace = load(route(k,move))["trace"]
                first = trace["turns"][0]
                feedback = first["feedback"]
                direct = feedback[0]["action"]
                reply = feedback[1]["action"] if len(feedback)>1 else None
                require(first["actual"]==(int(reply=="accept") if direct=="propose" and reply else None),
                        "event is not applicable")
                points = gain(state,view,move)
                alias = move["action"]!=direct
                records = [a for a in packet["evidence"]["actions"] if a["move"]==move]
                if records:
                    outcome = records[0]["outcomes"][0]
                    require(not alias and outcome["gain"]==points and outcome["cost"]==(2 if direct=="propose" else 1),
                            "calculation drift")
                if direct=="accept" or reply=="accept":
                    require(points-view["actions_elapsed"]-len(feedback)==trace["score"],"accepted value mismatch")
                elif direct=="withdraw" or reply=="withdraw":
                    require(-view["actions_elapsed"]-len(feedback)==trace["score"],"withdrawal value mismatch")
                final = trace["score"]
                if arm=="program":
                    reference = final
                    p = data["program"]["p"]
                elif arm=="draft":
                    p = (data["draft"]["prediction"] or {}).get("probability")
                else:
                    p = load(ROOT/"choices"/tag/arm/(k+".json"))["p"]
                if first["actual"] is None:
                    p = None
                rows.append(dict(key=k,seat=case["evaluated_seat"],opening=case["opening_sha256"],arm=arm,
                    historical_change=options["draft"]!=options["program"],
                    source="program" if move==options["program"] else "draft" if move==options["draft"] else "other",
                    action=direct,reply=reply,alias=alias,own_gain=points,actual=first["actual"],p=p,
                    turns=len(trace["turns"]),score=final,vs_program=final-reference))
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tag",choices=("primary","scope","live"),default="primary")
    args=p.parse_args()
    tag=args.tag
    arms={"primary":ARMS,"scope":ARMS[:2],"live":("tool",)}[tag]
    records=events(tag,arms)
    export(tag+"_events",records)
    counts=[]
    for arm in ("program","draft",*arms):
        rows=[r for r in records if r["arm"]==arm]
        scores=[(r["p"]-r["actual"])**2 for r in rows if r["p"] is not None]
        losses=[r for r in rows if r["vs_program"]<0]
        def amount(action):
            return -sum(r["vs_program"] for r in losses if r["reply"]==action)
        stat=dict(arm=arm,n=len(rows),**{s:sum(r["source"]==s for r in rows) for s in ("program","draft","other")},
                  aliases=sum(r["alias"] for r in rows),events=sum(r["actual"] is not None for r in rows),
                  forecasts=len(scores),brier=fmean(scores) if scores else None,
                  loss_if_withdraw=amount("withdraw"),loss_if_accepted=amount("accept"),
                  loss_remaining=-sum(r["vs_program"] for r in losses)-amount("withdraw")-amount("accept"),
                  loss_total=-sum(r["vs_program"] for r in losses),
                  gain_total=sum(max(r["vs_program"],0) for r in rows))
        counts.append(stat)
        print(arm,"source",stat["program"],stat["draft"],stat["other"],"gain",stat["gain_total"],
              "loss",stat["loss_total"],"loss keys",[(r["key"],r["vs_program"]) for r in losses])
    export(tag+"_choices",counts)
    if tag=="live":
        panels = panel()
        checks = []
        for row in records:
            if row["arm"]!="tool":
                continue
            k = row["key"]
            result = load(ROOT/"choices/live/tool"/(k+".json"))
            if not result["receipts"]:
                continue
            case = panels[k][0]
            with native.opening(case) as (env,state):
                view = native.prompt.observation(env,state,case["evaluated_seat"],1)["state"]
                for entry in result["receipts"]:
                    for item in entry["actions"]:
                        move = item["move"]
                        points = gain(state,view,move)
                        checks.append(dict(key=k,move=dump(move),chosen=move==result["move"],
                            forecast=item["forecast"],reported=item["outcomes"][0]["gain"],
                            gain_if_agreed=points,correct=item["outcomes"][0]["gain"]==points))
        print("voluntary",len(checks),"verified",sum(c["correct"] for c in checks))
        if checks:
            export("live_candidates",checks)


if __name__=="__main__":
    main()
