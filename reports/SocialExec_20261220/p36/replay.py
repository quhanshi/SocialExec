"""Run only two pre-reviewed P35 programs in local Docker on the same archived RHS inputs."""
import json
import re

from reports.SocialExec_20261220.p35.replay import projection
from reports.SocialExec_20261220.p35.regression import IMAGE
from .run import ARM, CONTROL, HERE, check, read, sha256_file
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import feedback, parallel, unified
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend

SHA = "ac407d00b10f04943fb1c6fa66183f9a62725694f6470c93e87e62db89a4257d"


def archive():
    f = CONTROL/"transcripts"/"b5ec006fba6b31e18ca3.json"
    check(sha256_file(f)==SHA,"review source before running any code")
    return read(f)["turns"]


def main():
    turns = archive()
    ws = ShellWorkspace(episode="paired",seat="seeker",backend=ShellBackend(image=IMAGE),
                        **workspace_options(ARM))
    ws.forecast_benchmark = "rhs"
    report = []
    for t in turns:
        n = t["turn_idx"]
        rows = [tuple(map(int,x)) for x in re.findall(
            r"- Round (\d+): you=([01]), opponent=([01]), payoff=(-?1)",t["first"]["user"])]
        check([r[0] for r in rows] == list(range(1,n)), "archive prefix")
        for k in range(max(ws.round+1,1),n+1):
            projection(ws,rows,k)
        scores = parallel.summarize(ws.audit,ws.files,"rhs",json.loads(ws._prior_moves),"seeker")
        check(scores.get("n",0)==max(0,n-14),"before/after boundary")
        start = len(ws.audit)
        receipts = []
        if n>13:
            receipts.append(ws.dispatch("bash",{"command":unified.RUN_CHECK},scheduled=True))
        if n<=14:
            cmd = t["audit"]["bash_audit"][-1]["command"]
            check(cmd.startswith("python -m w <<'PY'"),"R2 command")
            receipts.append(ws.dispatch("bash",{"command":cmd}))
        else:
            check(parallel.ready(ws.files,ws.audit),"eligible trial")
            receipts.append(ws.dispatch("bash",{"command":parallel.RUN_TRIAL},scheduled=True))
        entries = ws.audit[start:]
        for e in entries:
            check(unified._complete(e),e["stderr"][-240:])
            e["result_delivered"] = True  # receipt read by this evaluator, no model calls
        active = feedback.commit(entries,ws.files)
        other = parallel.commit(entries,ws.files,active)
        check(active and active["primary"]=="alt_opp" and active["value"]==1-rows[-1][2],"old function")
        if n>=14:
            check(other and other["primary"]=="last_opp" and other["value"]==rows[-1][2],"new function")
        # Only after registration compare the frozen historical observations.
        outcome = t["outcome"]
        report.append(dict(turn=n,active=active["value"],trial=(other or {}).get("value"),online_before=scores,
                           receipts=receipts,observed=outcome["opponent_choice"],original_choice=outcome["choice"]))
    paired = [x for x in report if x["trial"] is not None]
    totals = dict(n=len(paired),active_hits=sum(t["active"]==t["observed"] for t in paired),
                  trial_hits=sum(t["trial"]==t["observed"] for t in paired),
                  original_hits=sum(t["original_choice"]==t["observed"] for t in paired))
    check((totals["n"],totals["active_hits"],totals["trial_hits"])==(3,2,1),"R2 replay")
    (HERE/"paired_replay.json").write_text(json.dumps(dict(sha256=SHA,totals=totals,steps=report),
                                                      ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(totals)


if __name__=="__main__":
    main()
