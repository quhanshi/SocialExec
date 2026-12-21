"""Deterministic Docker replay of P34 diagnostic cases. No model or native future rollout."""
import csv
import json
from pathlib import Path
import re

from reports.SocialExec_20261220.p34 import run as base
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import feedback, unified
from socialrsi.workspace.shell import ShellWorkspace

HERE = Path(__file__).resolve().parent
# Manual transcriptions of the two rules in each P34 diagnostic. Never sent to live agents.
PAIRS = {
    ("s03","ToM2"): ("opp[-2] if len(opp)>=3 else None", "opp[-3] if len(opp)>=3 else None"),
    ("s04","ToM2"): ("int(sum(opp[-5:])>=3) if len(opp)>=5 else None", "opp[-8] if len(opp)>=8 else None"),
    ("s05","WSLS"): ("opp[-1] if opp else None", "1-my[-1] if my else None"),
}


def projection(ws, rows, n):
    hist = [dict(round=i, my_choice=m, opponent_choice=o, my_payoff=p)
            for i,m,o,p in rows[:n-1]]
    ws.begin_turn(context=dict(round=n,seat="seeker"),history=[],events=[],public_moves=hist,
                  parameters=dict(round_history=hist,role="seeker",round_no=n,max_rounds=50,
                                  cumulative_payoff=sum(r["my_payoff"] for r in hist)))


def replay(pair, source, checks):
    a,b = PAIRS[pair]
    cmd = ("python -m w <<'PY'\nimport w\n"
           f"def old(my,opp): return {a}\ndef alt(my,opp): return {b}\n"
           "w.test({'old':old,'alt':alt},use='old')\nPY")
    ws = ShellWorkspace(episode="offline",seat="seeker",**workspace_options("socialexec_v4"))
    ws.forecast_benchmark = "rhs"
    output = []
    for t in source["turns"]:
        n = t["turn_idx"]
        if n not in checks:
            continue
        rows = [tuple(map(int,r)) for r in re.findall(
            r"- Round (\d+): you=([01]), opponent=([01]), payoff=(-?1)",t["first"]["user"])]
        base.check([r[0] for r in rows]==list(range(1,n)), "only available earlier events")
        for j in range(max(1,ws.round+1),n+1):
            projection(ws,rows,j)
        scheduled = bool(output)
        start = len(ws.audit)
        receipt = ws.dispatch("bash", {"command":unified.RUN_CHECK if scheduled else cmd}, scheduled=scheduled)
        entry, = ws.audit[start:]
        entry["result_delivered"] = True  # Simulated consumption of this receipt by the offline evaluator.
        f = feedback.commit([entry],ws.files)
        base.check(f and f["primary"]=="old" and unified.check_ready(ws.files,ws.audit),receipt)
        old,alt = f["candidates"]["old"], f["candidates"]["alt"]
        base.check(f["cursor"]==n-1 and f["value"]==t["audit"]["forecast"]["value"],"primary mismatch")
        # Now reveal the archived result. No changes to the next historical input.
        expected = checks[n]
        y = t["outcome"]["opponent_choice"]
        base.check((old["value"],alt["value"],y) == tuple(int(expected[k]) for k in ("registered","value","target")),
                   "P34 diagnostic mismatch")
        output.append(dict(seed=pair[0],opponent=pair[1],turn=n,scheduled=scheduled,receipt=receipt,
                           old=old,alt=alt,observed=y,actual_choice=t["outcome"]["choice"],
                           fixed=old["value"]!=y and alt["value"]==y,
                           harmed=old["value"]==y and alt["value"]!=y))
    return output


def main():
    with (base.HERE/"checks.csv").open(encoding="utf-8-sig") as file:
        checks = list(csv.DictReader(file))
    results = []
    for episode in base.p.read_jsonl(base.RUN/"episodes.jsonl"):
        pair = episode["item_id"][-3:],episode["other_roles"]
        if episode["arm_alias"]!="SocialExecV3" or pair not in PAIRS:
            continue
        expected = {int(x["turn"]):x for x in checks if (x["seed"],x["opponent"])==pair}
        results.extend(replay(pair,base.read(base.RUN/episode["trace"]),expected))
    base.check(len(results)==len(checks)==10,"replay coverage")
    summary = dict(observations=len(results), auto=sum(r["scheduled"] for r in results),
                   old=sum(r["old"]["value"]==r["observed"] for r in results),
                   alt=sum(r["alt"]["value"]==r["observed"] for r in results),
                   played=sum(r["actual_choice"]==r["observed"] for r in results),
                   fixed=sum(r["fixed"] for r in results), harmed=sum(r["harmed"] for r in results))
    print(summary)
    (HERE/"diagnostic.json").write_text(json.dumps(dict(summary=summary,turns=results), indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    main()
