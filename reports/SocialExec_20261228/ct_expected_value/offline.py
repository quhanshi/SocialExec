"""Read-only diagnostics on the frozen, *pre-action* reports. No model needed."""
from pathlib import Path
import csv
import json
from statistics import fmean

from socialrsi.experiments.socialexec_main.expectation import compare_values
from ..ct_compare.study import HERE as PRIOR, ROOT as ARCHIVE, load, dump, require
from ..ct_compare.inputs import cohort

HERE = Path(__file__).resolve().parent


def export(name,rows):
    with (HERE/(name+".csv")).open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def legacy(a):
    """Only use information in the earlier single-event schema. Preserve unknown net values."""
    out=a["outcomes"]
    require(1<=len(out)<=2,"unexpected historical schema")
    p=a["forecast"] if len(out)==2 else 1.
    rows=[dict(out[0],p=p,terminal=True,continuation=0)]
    if len(out)==2:
        require(out[1]["gain"] is None and out[1]["cost"] is None,"new information in archive")
        rows.append(dict(out[1],p=1-p,terminal=False,continuation=None))
    return rows


def history(tag):
    scored={r["key"]:r for r in csv.DictReader((PRIOR/(tag+"_games.csv")).read_text().splitlines())}
    rows=[]
    for k,packet in cohort(tag).items():
        a=packet["evidence"]["actions"]
        opts=[legacy(x) for x in a]
        comparison=compare_values(opts)
        # A diagnostic of the earlier program's scalar approximation only.
        simple=[x[0]["p"]*x[0]["gain"]-x[0]["cost"] for x in opts]
        pair=len(a)==2
        row=scored[k]
        require(a[0]["move"]==json.loads(row["program_move"]) and
                a[-1]["move"]==json.loads(row["draft_move"]),"historical action mismatch")
        rows.append(dict(tag=tag,key=k,paired=pair,candidates=len(a),
                         point_values=sum(x["expected"] is not None for x in comparison["values"]),
                         simple_margin=simple[-1]-simple[0],net_at_tie=dump(comparison["missing_returns"]),
                         actual_delta=float(row["draft"])-float(row["program"])))
    return rows


def sensitivity():
    # One worked arithmetic check, excluded from the workspace and all decision packets.
    packet=load(ARCHIVE/"packets/primary/C058.json")
    action,alt=packet["evidence"]["actions"]
    elapsed=packet["data"]["view"]["actions_elapsed"]
    current=action["outcomes"][0]
    immediate=current["gain"]-current["cost"]-elapsed
    proposal=alt["outcomes"][0]
    success=proposal["gain"]-proposal["cost"]-elapsed
    end=-proposal["cost"]-elapsed
    continued=immediate-2  # hypothetical same terms after two additional actions
    require((immediate,success,continued,end)==(498,547,496,-3),"scenario drift")
    def outcome(name,p,gain,extra=0):
        return dict(condition=name,p=p,gain=gain,cost=0,continuation=extra,terminal=extra==0)
    rows=[]
    for source,p in (("review",load(ARCHIVE/"choices/primary/computed/C058.json")["p"]),
                     ("program",alt["forecast"])):
        def calculate(q):
            return compare_values([[outcome("now",1,immediate)],
                    [outcome("success",p,success),outcome("continued",1-p-q,0,continued),
                     outcome("ended",q,end)]])
        boundary=next(x["p_at_tie"] for x in calculate(0)["thresholds"]
                      if x["branch"]==2 and x["balancing_branch"]==1)
        require(abs(calculate(boundary)["comparisons"][0]["delta_bounds"][0])<1e-8,"threshold")
        for q in (0,.01,.02,.05,boundary):
            out=calculate(q)
            rows.append(dict(source=source,p_success=p,p_ended=q,p_continued=1-p-q,immediate=immediate,
                    if_accepted=success,if_continued=continued,if_ended=end,p_end_at_tie=boundary,
                    expected=out["values"][1]["expected"],margin=out["comparisons"][0]["delta_bounds"][0]))
    return rows


def pooled_diagnostic(tag):
    """Exploratory leave-one-board-out continuation estimate, no new model.

    Only public outcomes of other boards played by the frozen reference
    contribute to estimates. The same pooled estimates apply to both actions
    of a test case. This cannot measure the model's reaction to evidence.
    """
    with (PRIOR/"primary_events.csv").open(encoding="utf8") as f:
        history=[r for r in csv.DictReader(f) if r["arm"]=="program" and r["actual"]=="0"]
    with (PRIOR/(tag+"_games.csv")).open(encoding="utf8") as f:
        cases={r["key"]:r for r in csv.DictReader(f)}
    packets=cohort("primary")
    outcomes=[]
    for r in history:
        v=packets[r["key"]]["data"]["view"]
        outcomes.append((r["opening"],int(r["turns"])==1,float(r["score"])+v["actions_elapsed"]))
    result=[]
    for k,packet in cohort(tag).items():
        actions=packet["evidence"]["actions"]
        if len(actions)<2:
            continue
        opening=cases[k]["opening"]
        terminal,continued=[[z for board,end,z in outcomes if board!=opening and end==flag] for flag in (True,False)]
        require(terminal and continued,"empty historical branch")
        n=len(terminal)+len(continued)
        options=[]
        for action in actions:
            known=legacy(action)
            b=known[0]
            if len(known)==1:
                options.append([b])
            else:
                rest=1-b["p"]
                options.append([b,
                    dict(condition="ended",p=rest*len(terminal)/n,gain=fmean(terminal),
                         cost=0,terminal=True,continuation=0),
                    dict(condition="continued",p=rest*len(continued)/n,gain=0,
                         cost=0,terminal=False,continuation=fmean(continued))])
        # Charge timing is bundled in the historical net returns above.
        calc=compare_values(options)
        first,second=[r["expected"] for r in calc["values"]]
        change=second>first
        delta=float(cases[k]["draft"])-float(cases[k]["program"])
        result.append(dict(tag=tag,key=k,opening=opening,training_count=n,ended_count=len(terminal),
            continued_count=len(continued),continued_net=fmean(continued),program_estimate=first,
            draft_estimate=second,choose_draft=change,delta_vs_program=delta if change else 0,
            draft_delta=delta,thresholds=dump(calc["thresholds"]),assumed_branches=dump(options)))
    return result


if __name__=="__main__":
    total=[]
    for tag in ("primary","scope"):
        rows=history(tag)
        pairs=[x for x in rows if x["paired"]]
        require((len(rows),len(pairs))==((67,13) if tag=="primary" else (16,16)),"coverage")
        print(tag,"actions",sum(x["candidates"] for x in rows),
              "identified",sum(x["point_values"] for x in rows),
              "both",sum(x["point_values"]==2 for x in pairs),
              "break even",sum(x["net_at_tie"]!="[]" for x in pairs),
              "negative",sum(x["simple_margin"]<0 for x in pairs),
              "unrealized gains",sum(x["actual_delta"] for x in pairs if x["simple_margin"]<0 and x["actual_delta"]>0))
        total+=rows
    export("historical_coverage",total)
    scenarios=sensitivity()
    export("sensitivity",scenarios)
    print("thresholds",{r["source"]:r["p_end_at_tie"] for r in scenarios})
    pooled=pooled_diagnostic("primary")+pooled_diagnostic("scope")
    require(len(pooled)==29,"wrong diagnostic set")
    export("pooled_diagnostic",pooled)
    print("pooled",len(pooled),"changed",sum(r["choose_draft"] for r in pooled),
          "gain",sum(r["delta_vs_program"] for r in pooled))
