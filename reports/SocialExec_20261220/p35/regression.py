"""Replay just four pre-reviewed R1 commands in the pinned offline Docker sandbox."""
import json
import re

from .replay import HERE, projection
from .run import check, read, run_dir, sha256_file
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend

TRACE = "c4c88a911cc7b4ad395be7a90a276a72256b997fe4755950eb33086a1f092959"
IMAGE = "sha256:13b17740058fba4900bcf2207822cc87f9bc14123887bf6b5b28c0ca56313e66"


def main():
    path = run_dir("r1")/"transcripts"/"b5ec006fba6b31e18ca3.json"
    check(sha256_file(path)==TRACE, "unexpected transcript")
    turns = {t["turn_idx"]: t for t in read(path)["turns"]}
    reports = []
    for n in (13,15,16):
        t = turns[n]
        rows = [tuple(map(int,x)) for x in re.findall(
            r"- Round (\d+): you=([01]), opponent=([01]), payoff=(-?1)", t["first"]["user"])]
        check([r[0] for r in rows]==list(range(1,n)), "history")
        ws = ShellWorkspace(episode="offline", seat="seeker", backend=ShellBackend(image=IMAGE),
                            **workspace_options("socialexec_v4"))
        ws.forecast_benchmark = "rhs"
        for i in range(1,n+1):
            projection(ws,rows,i)
        events = t["audit"]["bash_audit"]
        if n == 16:
            # Same source as the scheduled incumbent, tested on the visible t16 prefix.
            actions = [turns[15]["audit"]["bash_audit"][-1], events[-1]]
        else:
            actions = [e for e in events if e["exit_code"]]
            check(len(actions)==1, "expected one failed test")
        for e in actions:
            check(e["command"].startswith("python -m w <<'PY'"), "command type")
            receipt = ws.dispatch("bash", {"command":e["command"]})
            f = ws.audit[-1].get("forecast")
            check(f and ws.audit[-1]["exit_code"]==0 and len(receipt)<=900, receipt)
        if n==16:
            change = f["revision"]
            check(change["value"]==0 and f["value"]==1 and change["overlap"]==14, "switch")
        else:
            check(len(f["candidates"])=={13:9,15:7}[n],"all candidates included")
        reports.append(dict(turn=n,count=len(f["candidates"]),primary=f["primary"],receipt=receipt,
                            revision=f.get("revision")))
    (HERE/"regression.json").write_text(json.dumps(reports,indent=2)+"\n",encoding="utf8")
    print("Two rejected R1 programs now pass. R1 reversal evidence:", reports[-1]["revision"])


if __name__=="__main__":
    main()
