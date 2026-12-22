"""Post-game diagnostic: reconstruct the same lag evidence for both realized RHS histories.

Only R17 was shown these checks. This cannot simulate how A would change its future actions.
"""
import argparse
import csv
from collections import defaultdict
from math import fsum, isclose
from statistics import mean

from reports.SocialExec_20261220.p60.verify import write
from socialrsi.agents.social_tom.deliberation.consequences import Exposure, sequential_scores
from .analyze import verified
from .run import HERE, check, prev

BATCHES = ("rhs_repeat","rhs_cross","rhs_new")


def path_summary(record, steps=None):
    g = record["game"]
    role = g["seat"]
    history = []
    shown = {r["decision"]:r for r in record["extra"]}
    eligible = hits = followed = win_on_signal = payoff_else = 0
    expected_on_signal = []
    for step in record["detail"]:
        prior = Exposure(dict(role=role,round_history=history))
        forecast = prior.consensus
        i = step["decision"]
        if g["arm"]=="SD":
            check(shown[i]["predicted"]==forecast and shown[i]["actual"]==step["opponent"]
                  and shown[i]["final"]==step["action"], "Lag reconstruction differs from logged evidence")
        if steps is not None:
            draft = shown[i]["draft"] if g["arm"]=="SD" else step["action"]
            def conflict(action):
                return forecast is not None and ((action==forecast)!=(role=="seeker"))
            steps.append(dict(cohort="new" if g["batch"]=="rhs_new" else "original",
                              other=g["other"],arm=g["arm"],start=1+10*((i-1)//10),
                              signal=forecast is not None,wrong_signal=forecast is not None and
                              forecast!=step["opponent"],draft_conflict=conflict(draft),
                              final_conflict=conflict(step["action"]),changes=draft!=step["action"],
                              payoff=step["payoff"],expected=step["expected"]))
        if forecast is not None:
            eligible += 1
            hits += int(step["opponent"]==forecast)
            followed += int((step["action"]==forecast)==(role=="seeker"))
            win_on_signal += int(step["payoff"]==1)
            expected_on_signal.append(step["expected"])
        else:
            payoff_else += step["payoff"]
        history.append(dict(my_choice=step["action"],opponent_choice=step["opponent"]))
    check(2*win_on_signal-eligible+payoff_else==g["score"], "RHS payoff split mismatch")
    return dict(batch=g["batch"],item=g["item"],seat=role,other=g["other"],seed=g["seed"],arm=g["arm"],
                rounds=len(history),score=g["score"],expected=g["rhs_expected"],
                realized_minus_expected=g["score"]-g["rhs_expected"],
                signal=eligible,signal_correct=hits,action_aligned=followed,won_on_signal=win_on_signal,
                net_on_signal=2*win_on_signal-eligible,expected_on_signal=fsum(expected_on_signal),
                net_off_signal=payoff_else,own_brier=sequential_scores(history,"my_choice"),
                other_brier=sequential_scores(history,"opponent_choice"))


def group_summary(rows):
    groups = defaultdict(list)
    for row in rows:
        cohort = "new" if row["batch"]=="rhs_new" else "original"
        groups[cohort,row["other"],row["arm"]].append(row)
    for (cohort,other,arm),part in sorted(groups.items()):
        def total(k):
            return sum(r[k] for r in part)
        check(len(part)==6 and len({r["seed"] for r in part})==3
              and all(r["rounds"]==50 for r in part),"Unbalanced RHS cohort")
        result = {k:total(k) for k in ("rounds","signal","signal_correct","action_aligned","won_on_signal",
                                       "net_on_signal","expected_on_signal","net_off_signal","score","expected",
                                       "realized_minus_expected")}
        check(isclose(result["score"],result["expected"]+result["realized_minus_expected"],abs_tol=1e-8),
              "RHS residual mismatch")
        yield dict(cohort=cohort,other=other,arm=arm,games=len(part),**result,
                   own_brier=mean(r["own_brier"] for r in part),other_brier=mean(r["other_brier"] for r in part))


def windows(steps):
    groups = defaultdict(list)
    for s in steps:
        groups[s["cohort"],s["other"],s["arm"],s["start"]].append(s)
    for (cohort,other,arm,start),members in sorted(groups.items()):
        check(len(members)==60,"Incomplete ten-round interval")
        yield dict(cohort=cohort,other=other,arm=arm,start=start,end=start+9,rounds=len(members),
                   **{k:sum(m[k] for m in members) for k in
                      ("signal","wrong_signal","draft_conflict","final_conflict","changes","payoff","expected")})


def repeated_sections(records):
    """Compare the same opening, split at round 10. No crossover games or new seeds."""
    panel = prev.HERE / "SD2"
    with (panel / "games.csv").open(encoding="utf-8-sig", newline="") as f:
        previous = {(x["pair"], x["arm"]):x for x in csv.DictReader(f) if x["game"] == "rhs"}
    history = defaultdict(list)
    with (panel / "rhs_audit.csv").open(encoding="utf-8-sig", newline="") as f:
        for x in csv.DictReader(f):
            history[x["item"], x["seat"], x["other"], x["arm"]].append(x)
    check(len(history) == len(previous) == len(records) == 12, "Expected two six-pair panels")
    for r in records:
        g = r["game"]
        old = previous[g["pair"], g["arm"]]
        keys = ("item", "seat", "other", "arm")
        prior = history[tuple(g[k] for k in keys)]
        check(g["batch"] == "rhs_repeat" and g["opening"] == old["opening"]
              and int(old["seed"]) == g["seed"], "Not a matched RHS repeat")
        for panel_id, game, turns in (("P61", old, prior), ("P62", g, r["detail"])):
            payoffs = [int(t["payoff"]) for t in turns]
            truth = fsum(float(t["expected"]) for t in turns)
            check([int(t["decision"]) for t in turns] == list(range(1, 51))
                  and sum(payoffs) == float(game["score"])
                  and isclose(truth, float(game["rhs_expected"]), abs_tol=1e-8), "Section score mismatch")
            yield dict(panel=panel_id, seed=g["seed"], **{k:g[k] for k in keys},
                       first_action=int(turns[0]["action"]), first_payoff=payoffs[0],
                       rounds_1_10=sum(payoffs[:10]), rounds_11_50=sum(payoffs[10:]),
                       score=sum(payoffs), expected=truth, residual=sum(payoffs)-truth)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--original-only",action="store_true")
    args = cli.parse_args()
    cases = BATCHES[:2] if args.original_only else BATCHES
    steps = []
    replayed = {b:verified(b)["records"] for b in cases}
    rows = [path_summary(r,steps) for b in cases for r in replayed[b]]
    summary = list(group_summary(rows))
    for s in summary:
        print(s["cohort"],s["other"],s["arm"],s["score"],round(s["expected"],2),
              "eligible",s["signal"],"correct",s["signal_correct"],"aligned",s["action_aligned"])
    if not args.original_only:
        write(HERE/"rhs_signal_games.csv",rows)
        write(HERE/"rhs_signal_groups.csv",summary)
        write(HERE/"rhs_windows.csv",list(windows(steps)))
        write(HERE/"rhs_sections.csv",list(repeated_sections(replayed["rhs_repeat"])))


if __name__ == "__main__":
    main()
