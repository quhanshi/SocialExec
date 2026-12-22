"""Diagnose comparison estimates and maintenance from P60. Never execute model-authored source."""
import ast
import csv
from hashlib import sha256
from math import fsum, isclose
from statistics import mean

from reports.SocialExec_20261220.p60.diagnosis.replay_visible import OUT, identity, records
from reports.SocialExec_20261220.p60.verify import HERE, check, write
from socialrsi.agents.social_tom.review import sensitivity
from socialrsi.workspace.adaptation import render


def hit(seat, action, other):
    return int((action == other) == (seat == "seeker"))


def inspect_install(command, version):
    """Static check for this batch's six literal-probability programs. Never import or execute them."""
    first, lines = command.strip().split("\n", 1)
    check(first.endswith("python -m w compare <<'PY'") and lines.endswith("\nPY"), "Unexpected installer")
    source = lines[:-2]
    check(sha256(source.encode()).hexdigest() == version, "Not the executed version")
    tree = ast.parse(source)
    calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n,ast.Call)]
    refs = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n,ast.Attribute)]
    check(calls == ["w.branches"] and refs == calls and
          [ast.unparse(n) for n in ast.walk(tree) if isinstance(n,(ast.Import,ast.ImportFrom))] == ["import w"],
          "Recheck program inputs")
    assignments = [n for n in ast.walk(tree) if isinstance(n,ast.Assign)
                   and isinstance(n.value,ast.Constant) and type(n.value.value) is float]
    var, = assignments
    return ast.unparse(var.targets[0]), var.value.value


def score_table(audit, seat, event):
    selection = audit["action_comparison"]
    entry, = [b for b in audit["bash_audit"] if b["call"]==selection["call"] and b.get("comparison")]
    table = entry["comparison"]
    check(entry["result_delivered"] and table["version"]==selection["version"] and
          table["cursor"]==event["round"]-1 and entry.get("comparison_committed")==selection["selected"],
          "Table and action not aligned")
    rows = table["rows"]
    check({r["action"]["action"] for r in rows}=={0,1} and len(rows)==2, "Missing actions")
    review = audit["decision_review"]
    draft = review["draft"]
    check(sensitivity(table,draft)==review["sensitivity"],"Review input drift")
    corrected, probs, wrong = [], [], []
    for row in rows:
        action = row["action"]["action"]
        responses = []
        for other, p, u in row["responses"]:
            value = 2*hit(seat,action,other)-1
            responses.append([other,p,value])
            if value != u:
                wrong.append(f"a{action}/op{other}")
        check({y for y,_,_ in responses}=={0,1}, "Missing reply")
        probs.append(next(p for y,p,u in responses if y==1))
        corrected.append(dict(row,responses=responses,expected=sum(p*u for _,p,u in responses)))
    check(probs[0]==probs[1] and probs[0]!=.5, "Unexpected simultaneous estimates")
    def leader(rs):
        check(rs[0]["expected"]!=rs[1]["expected"], "Tied leader")
        return max(rs,key=lambda x:x["expected"])["action"]["action"]
    calc = sensitivity(dict(table,rows=corrected),draft)
    return dict(version=selection["version"], p_one=probs[0], automatic=int(bool(entry.get("scheduled_check"))),
                top=leader(rows), corrected_top=leader(corrected), wrong_values=" ".join(wrong),
                mix_original=int("mix" in review["sensitivity"]), mix_corrected=int("mix" in calc))


def estimates(history):
    """One-step baselines. Inputs contain only earlier (my action, opponent action) pairs."""
    def laplace(rows):
        return (1+sum(y for _,y in rows))/(2+len(rows))
    same_mine = [history[i] for i in range(1,len(history)) if history[i-1][0]==history[-1][0]]
    same_other = [history[i] for i in range(1,len(history)) if history[i-1][1]==history[-1][1]]
    return dict(marginal=laplace(history), prev_mine=laplace(same_mine), prev_other=laplace(same_other))


def episode(row, trace, installed):
    seat = row["evaluated_seat"]
    history, data = [], []
    for turn,event in zip(trace["turns"],[e for e in trace["events"] if e["kind"]=="rhs_round"],strict=True):
        predictions = estimates(history)
        a = turn["audit"]
        d = a["decision_review"]
        n = turn["turn_idx"]
        mine = event[seat+"_action"]
        other = event["hider_action" if seat=="seeker" else "seeker_action"]
        check(n==event["round"]==len(history)+1 and mine==a["submitted_action"]["payload"]["action"] and
              2*hit(seat,mine,other)-1 == event["eval_payoff"], "Payoff mismatch")
        checks = a.get("bash_audit",[])
        for b in checks:
            if "compare.py" in b.get("changed",{}):
                v = b["changed"]["compare.py"]
                check(v==b["comparison"]["version"],"Unexpected install")
                installed[v] = inspect_install(b["command"],v)
        feedback = a.get("adaptation", {})
        alarm = feedback.get("review_due",False)
        review_trigger = "feedback" in d.get("triggers",[])
        check(review_trigger == alarm, "Alert flag mismatch")
        if alarm:
            check(feedback["comparison"]["turn"]==n-1 and render(feedback) in a["workspace_hint"] and
                  "undermines the rule" in d["instruction"], "Missing reminder")
        manual = [b for b in checks if not b.get("scheduled_check")]
        x = dict(**identity(row,turn), factual=mine, actual_other=other,
                 prev_actual=history[-1][1] if history else None,
                 draft_hit=hit(seat,d["draft"]["action"],other), actual_hit=hit(seat,mine,other),
                 revised=int(bool(d["changed"])), alarm=int(alarm), alert_reason=" ".join(
                     feedback.get("comparison",{}).get("reasons",[])), scheduled=len(checks)-len(manual),
                 manual=len(manual), tool_calls=turn["budget"]["tool_calls"], model_calls=turn["budget"]["model_calls"],
                 first_stage=turn["call_records"][0]["stage"],
                 changed_script=int(any("compare.py" in b.get("changed",{}) or "compare.py" in b.get("deleted",[])
                                        for b in checks)),
                 rejected=sum(bool(b.get("comparison_error")) for b in checks), **predictions)
        if a.get("action_comparison"):
            x.update(score_table(a,seat,event))
            check(x["p_one"]==installed[x["version"]][1],"Nonconstant probability")
            x["top_hit"] = hit(seat,x["top"],other)
            x["draft_agrees"] = int(x["top"]==d["draft"]["action"])
        history.append((mine,other))
        data.append(x)
    check(len(data)==50,"Incomplete game")
    return data


def summarize(items):
    result = []
    for group in ("all","WSLS","ToM2"):
        for sample in ("A+","S","S_with_table","S_without_table"):
            rows = [x for x in items if (group=="all" or x["other"]==group)
                    and x["arm"]==sample.split("_")[0]
                    and (sample in ("A+","S") or ("version" in x)==(sample=="S_with_table"))]
            def loss(k):
                return mean((a[k]-a["actual_other"])**2 for a in rows)
            table = sample=="S_with_table"
            result.append(dict(group=group, sample=sample, hands=len(rows), draft_hits=sum(r["draft_hit"] for r in rows),
                               actual_hits=sum(r["actual_hit"] for r in rows),
                               fixed_by_review=sum(1 for r in rows if not r["draft_hit"] and r["actual_hit"]),
                               harmed_by_review=sum(1 for r in rows if r["draft_hit"] and not r["actual_hit"]),
                               table_hits=sum(r["top_hit"] for r in rows) if table else None,
                               table_brier=loss("p_one") if table else None,
                               fixed_half_brier=.25, prefix_brier=loss("marginal"),
                               prev_mine_brier=loss("prev_mine"),prev_other_brier=loss("prev_other")))
    return result


def conditional_scores(trace, game):
    """Post-hoc scoring only, on each arm's own realized prefixes. Never an input to estimates."""
    first = game[0]
    seat = first["seat"]
    events = [e for e in trace["events"] if e["kind"] == "rhs_round"]
    draft_values, final_values, realized, realized_draft = [], [], [], []
    for t, e, x in zip(trace["turns"], events, game, strict=True):
        q = e["q_truth"]
        check(0 <= q <= 1 and e["round"] == x["decision"], "Invalid engine probability")
        draft = t["audit"]["decision_review"]["draft"]["action"]
        final = x["factual"]
        for action, dest in ((draft, draft_values), (final, final_values)):
            win_p = q if hit(seat, action, 1) else 1 - q
            dest.append(2 * win_p - 1)
        realized.append(e["eval_payoff"])
        realized_draft.append(2 * x["draft_hit"] - 1)
    expected = fsum(final_values)
    return dict(item=first["item"], seat=seat, other=first["other"], arm=first["arm"], hands=len(game),
                with_table=sum("version" in x for x in game),
                draft_score=sum(realized_draft), score=sum(realized),
                draft_expected=fsum(draft_values), final_expected=expected,
                local_change=sum(realized) - sum(realized_draft),
                local_change_expected=expected - fsum(draft_values),
                realized_minus_expected=sum(realized) - expected)


def main():
    installed, hands, alerts, conditional = {}, [], [], []
    for r,t in records():
        if r["benchmark"]!="rhs":
            continue
        game = episode(r,t,installed)
        conditional.append(conditional_scores(t,game))
        hands.extend(game)
        for i,x in enumerate(game):
            if not x["alarm"]:
                continue
            before = game[i-1]
            after = game[i+1] if i<49 else {}
            check(before["version"]==x["version"] and not before["top_hit"],"Wrong prior signal")
            alerts.append({k:x[k] for k in ("item","seat","other","decision","alert_reason","scheduled","manual",
                           "tool_calls","model_calls","first_stage","changed_script","rejected","draft_agrees",
                           "top_hit","draft_hit","actual_hit")} | dict(
                previous_top_hit=before["top_hit"],previous_action_hit=before["actual_hit"],
                next_top_hit=after.get("top_hit"),next_same_version=int(after["version"]==x["version"]) if after else None,
                later_edit=sum(y["changed_script"] for y in game[i+1:])))
    tables = [x for x in hands if "version" in x]
    check(len(hands)==1200 and len(tables)==140 and len(installed)==6 and len(alerts)==26,"Coverage drift")
    with (HERE/"evidence.csv").open(encoding="utf-8-sig",newline="") as stream:
        expected = {(x["item"],x["seat"],x["other"],int(x["decision"])):x
                    for x in csv.DictReader(stream) if x["game"]=="rhs" and x["version"]}
    check(len(expected)==len(tables),"Missing tables")
    for x in tables:
        raw = expected[x["item"],x["seat"],x["other"],x["decision"]]
        check(raw["version"]==x["version"] and isclose(float(raw["p_one"]),x["p_one"]) and
              all((raw[k]=="True")==bool(x[k]) for k in ("top_hit","draft_hit","actual_hit","alarm")),
              "Disagreement with paired study")
    versions = []
    for v,(var,p_one) in installed.items():
        rows = [x for x in tables if x["version"]==v]
        first=rows[0]
        check(len({(x["item"],x["seat"],x["other"]) for x in rows})==1,"Shared version")
        check(len(rows)>1 and not first["automatic"] and all(
            x["automatic"] and x["decision"] == first["decision"] + n
            for n, x in enumerate(rows[1:], 1)), "Unexpected version chronology")
        versions.append(dict(item=first["item"],seat=first["seat"],other=first["other"],start=first["decision"],
                             end=rows[-1]["decision"],version=v,variable=var,p_one=p_one,tables=len(rows),
                             automatic=sum(x["automatic"] for x in rows), first_hit=first["top_hit"],
                             first_reuse_hit=rows[1]["top_hit"],
                             reuse_hits=sum(x["top_hit"] for x in rows[1:]),
                             opponent_switches=sum(x["prev_actual"]!=x["actual_other"] for x in rows[1:]),
                             bad_values=first["wrong_values"],
                             top_changed_if_value_fixed=sum(x["corrected_top"]!=x["top"] for x in rows),
                             mix_missing=sum(x["mix_corrected"]>x["mix_original"] for x in rows),
                             **{k:sum(x[k] for x in rows) for k in ("top_hit","draft_hit","actual_hit","alarm")}))
    write(OUT/"rhs_versions.csv", versions)
    write(OUT/"rhs_baselines.csv",summarize(hands))
    write(OUT/"rhs_conditional.csv", conditional)
    write(OUT/"rhs_tables.csv",tables)
    write(OUT/"alerts.csv",alerts)
    print("Verified",len(hands),"hands,",len(tables),"tables,",len(installed),"installed sources,",len(alerts),"alerts.")


if __name__=="__main__":
    main()
