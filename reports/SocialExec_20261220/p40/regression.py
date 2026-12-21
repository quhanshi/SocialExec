"""Replay seven reviewed P39 commands inside the isolated image, without an LLM or future moves."""
import json
from pathlib import Path
import re

from reports.SocialExec_20261220.p35.regression import IMAGE
from reports.SocialExec_20261220.p35.replay import projection
from reports.SocialExec_20261220.p39.run import run_dir, check, read, sha256_file
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import parallel, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend

HERE=Path(__file__).resolve().parent
PINS={
    ("s03","WSLS"):"58a63a05dd594bf1faa9d64b8eb9f2e8565812de3fe2f1d026224bc478f1ea17",
    ("s03","ToM2"):"619bb5abf7c31bb3fb6c421692fa21f810eb9dc4879eacf0b8d7dc44dfd5e9bd",
    ("s04","WSLS"):"9f55a5ce9d4aa19999445c621a06bab7b51fda40cea1b3890bdf72c89fd126c4",
    ("s04","ToM2"):"e08a250cb5011c0b1c79efa295d0a2e621e3f6fec27af6fe9dfa12456d08fd19",
    ("s05","WSLS"):"5920c5acdf2b7a589382ab0cb1796e0204de4d51732aa403d7fc86657f37c8e0",
    ("s05","ToM2"):"aec0e91926f8fe319db907c322ef7ccd1e61625c374b95e838f051cff9823705",
}
CASES=[
    ("s03","ToM2",15,2,"number"),("s04","ToM2",16,1,"number"),("s05","ToM2",15,1,"number"),
    ("s03","WSLS",13,0,"ambiguous"),("s05","WSLS",16,2,"sole"),
    ("s04","WSLS",16,2,"adopt"),("s05","WSLS",15,2,"double"),
]


def invoke(ws,command,*,scheduled=False):
    start=len(ws.audit)
    receipt=ws.dispatch("bash",{"command":command},scheduled=scheduled)
    e,=ws.audit[start:]
    check(not e["warning"] and not e["timed_out"] and not e["truncated"],"execution integrity")
    return e,receipt


def replay(seed,opp,n,pos,kind):
    f,=[p for p in (run_dir(seed)/"transcripts").glob("*.json") if sha256_file(p)==PINS[seed,opp]]
    turns={t["turn_idx"]:t for t in read(f)["turns"]}
    t=turns[n]
    rows=[tuple(map(int,v)) for v in re.findall(
        r"- Round (\d+): you=([01]), opponent=([01]), payoff=(-?1)", t["first"]["user"])]
    check([r[0] for r in rows]==list(range(1,n)),"history")
    ws=ShellWorkspace(episode="offline",seat="seeker",backend=ShellBackend(image=IMAGE),
                      max_calls=4,**workspace_options("socialexec_v44"))
    ws.forecast_benchmark="rhs"
    for j in range(1,n+1):
        projection(ws,rows,j)
    if n>13:
        for k,src in turns[n-1]["files"].items():
            check(k in ("auto.py","trial.py") and digest(src["text"].encode())==src["sha256"],"saved version")
            ws.files[k]=src["text"].encode()
        ws.audit.extend(e for i in range(13,n) for e in turns[i]["audit"]["bash_audit"])
    events=t["audit"]["bash_audit"]
    for old in events[:pos]:
        check(old.get("scheduled_check") or old.get("trial_event")=="stage","unexpected preparation")
        event,_=invoke(ws,old["command"],scheduled=bool(old.get("scheduled_check")))
        check(not event["exit_code"] and not event["stderr"],"setup")
        key="forecast" if old.get("forecast") else "trial_forecast"
        check(all(event[key][k]==old[key][k] for k in ("primary","value","version","cursor","candidates")),
              "preparation did not match archived check")
    saved=dict(ws.files)
    old=events[pos]
    e,receipt=invoke(ws,old["command"])
    clean=not e["exit_code"] and not e["stderr"]
    direct=kind in ("number","sole","adopt")
    if kind=="number":
        check("has no attribute 'n'" in old["stderr"] and clean and ws.files==saved and
              e["stdout"].startswith((f"n {n}",f"round {n}")),"decision number")
    elif kind=="ambiguous":
        check("missing 1 required" in old["stderr"] and e["exit_code"] and "use='NAME'" in receipt
              and not ws.files and not e.get("forecast"),"ambiguous primary must stay unresolved")
        chosen,_=invoke(ws,events[pos+1]["command"])
        check(chosen["forecast"]["primary"]=="alt","original retry chooses the rule")
    elif kind=="sole":
        check("missing 1 required" in old["stderr"] and clean and e["trial_event"]=="stage" and
              e["trial_forecast"]["primary"]=="mirror_not" and ws.files["auto.py"]==saved["auto.py"],
              "sole name")
    elif kind=="adopt":
        check(old["trial_event"]=="stage" and e["trial_event"]=="promote" and clean and
              ws.files=={"auto.py":saved["trial.py"]},"compound adoption")
    elif kind=="double":
        check(old["trial_event"]==e["trial_event"]=="rejected" and not clean and "promote alone" in receipt
              and ws.files==saved and parallel.ready(ws.files,ws.audit),"atomic duplicate rejection")
        retried,_=invoke(ws,parallel.PROMOTE)
        check(retried["trial_event"]=="promote" and ws.files=={"auto.py":saved["trial.py"]},"explicit retry")
    check(unified.check_ready(ws.files,ws.audit),"unarmed")
    return dict(seed=seed,opponent=opp,turn=n,kind=kind,old_exit=old["exit_code"],new_exit=e["exit_code"],
                old_traceback="Traceback " in old["stderr"],new_traceback="Traceback " in e["stderr"],
                command_sha256=digest(old["command"].encode()),direct=direct,followup_verified=not direct)


def main():
    items=[replay(*case) for case in CASES]
    result=dict(commands=len(items),direct=sum(x["direct"] for x in items),
                explicit_retry=sum(x["followup_verified"] for x in items),image=IMAGE,items=items)
    (HERE/"regression.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("Checked",len(items),"archived commands,",result["direct"],"direct and",
          result["explicit_retry"],"with explicit follow-up.")


if __name__=="__main__":
    main()
