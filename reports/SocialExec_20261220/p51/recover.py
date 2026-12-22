"""Replay only the two reviewed P50 commands inside the pinned offline Docker sandbox."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p50 import run as prior
from reports.SocialExec_20261220.p47.select import rows
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from socialrsi.experiments import social_tom_suite as suite

HERE=Path(__file__).resolve().parent
REVIEWED={
    2:"482867f6e5850bc7a2224a0511aba965d8fc2dfa26440dc75cdf393c08c3d69e",
    3:"afd9fdfc46ce52dec4603a76091e1636fe26d8201e2167b59c8013a1a640d15e",
}
p,check,read=prior.p,prior.check,prior.read


def reproduce():
    records=rows(prior.HERE/"decisions.csv")
    result=[]
    for slot,expected in REVIEWED.items():
        root=prior.directory(slot)
        ep,=p.read_jsonl(root/"episodes.jsonl")
        check(prior.sha256_file(root/ep["trace"])==records[slot-1]["trace_sha256"],"changed transcript")
        event=read(root/ep["trace"])["turns"][0]["audit"]["bash_audit"][0]
        cmd=event["command"]
        check(sha256(cmd.encode()).hexdigest()==expected and event["comparison_error"]=="Unexpected reply type",
              "refuse unreviewed program")
        m=read(root/"frozen_manifest.json")
        image=m["docker_image_id"]
        check(image and image==suite._docker_image_id(m["docker_image"]),"wrong Docker image")
        pr=p.load_prefix(prior.fixed.LABEL,prior.ROOT/"runs",m["upstream"],prior_views=True)
        ws=ShellWorkspace(episode="disposable",seat="P0",backend=ShellBackend(image=image),
                          **workspace_options("socialexec_v46"))
        ws.forecast_benchmark="ct"
        for proj in pr.prior_views:
            ws.begin_turn(**deepcopy(proj))
        ws.begin_turn(**p._trial_projection(p.SEATS["ct"](),pr.visible,"P0",2))
        msg=ws.dispatch("bash",{"command":cmd})
        bad=ws.audit[-1]
        check("Row 3" in msg and "accept, withdraw or propose" in msg and
              "comparison" not in bad and "compare.py" not in ws.files,"ambiguous response must fail closed")
        # Offline positive control only: explicitly specify acceptance for the ambiguous branches.
        # No production code does this substitution. It is not the model's decision.
        amended=cmd
        for prob in (("0.85","0.10") if slot==2 else ("0.30",)):
            old='"end": ('+prob if slot==2 else '"end":('+prob
            check(amended.count(old)==1,"incorrect control edit")
            amended=amended.replace(old,old.replace("end","accept"))
        ws.dispatch("bash",{"command":amended})
        table=ws.audit[-1]["comparison"]
        check(ws.files.get("compare.py") and len(table["rows"]) in (4,6),"invalid control")
        result.append(dict(slot=slot,command_sha256=expected,previous_error=event["comparison_error"],
                           revised_error=bad["comparison_error"],invalid_installed=int("comparison" in bad),
                           explicit_control_rows=len(table["rows"]),control_corrections=len(table["ct_checks"]["corrections"])))
    return result


if __name__=="__main__":
    results=reproduce()
    csv_report(HERE/"recovery.csv",results)
    print([(r["slot"],r["revised_error"],r["explicit_control_rows"]) for r in results])
