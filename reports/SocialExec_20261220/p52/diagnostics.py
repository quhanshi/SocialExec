"""Replay reviewed CT calls in the pinned isolated Docker guest. Never call a model."""
from copy import deepcopy
from hashlib import sha256

from reports.SocialExec_20261220.audit import csv_report
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from .run import HERE, STUDY, RECHECK, check, old, p, read, restore

# Each row names a verified attempt with a rejected call and an optional actual repair.
COMMANDS=(
    ("p51",3,0,1,"bd550f05fd5af1ec3fa9d9f33d953ecc81072d77eccf75b35ab1a9ba6958d275",None),
    ("p51",4,0,2,"7c1648e0f93bf036d43b5f7c6071e04ce4bc9e704f68c7459ca05abb56def4dc",
     "4ba5ab561a9b0eb1a1dd34b1ace20de85bb84c5ab78b2784e2e413c3b63222df"),
    ("p52",1,0,2,"68e6178188536ab48ddb91ef3fddda41ce772fbe8840249b657134a08bd4251a",
     "fa82816cbcc889100339604243ffa4d1d1f88f95ab7764ac81ad779f8052d63b"),
    ("p52",4,3,2,"431ee804a2b2b291a95c87d97e76d8ebb83d2762bf773787e52b0b0f8dddcaf0",
     "b40bb5bb28326467d6899ca37e93d77e669911a5dfb5f4700c6273ba42f5e3c2"),
    ("technical",2,1,2,"df70629f4da49904003f2260068b9365de50072ec5da6ead690e3a28c28c7dda",None),
)


def invoke(ws,entry,digest):
    cmd=entry["command"]
    check(sha256(cmd.encode()).hexdigest()==digest,"unreviewed command")
    ws.dispatch("bash",{"command":cmd})
    return ws.audit[-1]


def replay():
    prefix,m=restore()
    image=m["docker_image_id"]
    check(image and image==suite._docker_image_id(m["docker_image"]),"guest image changed")
    task,first=old.jobs()[2]
    adapter,state=old.native.initialize(task)
    adapter.advance_non_evaluated(state,None)
    opener=p._trial_projection(adapter,state,"P1",1)
    counter=p._trial_projection(p.SEATS["ct"](),prefix.visible,"P1",2)
    output=[]
    for label,slot,sample,decision,error_hash,fix_hash in COMMANDS:
        root=(first if decision==1 else old.jobs()[3][1]) if label=="p51" else STUDY if label=="p52" else RECHECK
        episode,=[e for e in p.read_jsonl(root/"episodes.jsonl") if e["repeat"]==sample]
        turn,=[t for t in read(root/episode["trace"])["turns"] if t["turn_idx"]==decision]
        entries=turn["audit"]["bash_audit"]
        ws=ShellWorkspace(episode="verification",seat="P1",backend=ShellBackend(image=image),
                          **workspace_options("socialexec_v46"))
        ws.forecast_benchmark="ct"
        for projection in ([opener] if decision==1 else [*prefix.prior_views,counter]):
            ws.begin_turn(**deepcopy(projection))
        original=entries[0]
        bad=invoke(ws,original,error_hash)
        hint=bad["comparison_error"]
        check(bad["exit_code"]==original["exit_code"] and "comparison" not in bad and "compare.py" not in ws.files
              and len(hint)<=150 and ("def outcomes(action)" if fix_hash else "python -") in hint,"diagnostics")
        unchanged=None
        if fix_hash:
            good=invoke(ws,entries[1],fix_hash)
            check(good.get("comparison")==entries[1]["comparison"] and "compare.py" in ws.files,
                  "repaired comparison changed")
            unchanged=1
        output.append(dict(study=label,slot=slot,decision=decision,failed_sha256=error_hash,repair_sha256=fix_hash,
                           original=original["comparison_error"],new=hint,invalid_installed=0,
                           same_repaired_table=unchanged))
    return output


if __name__=="__main__":
    results=replay()
    csv_report(HERE/"diagnostics.csv",results)
    print(len(results),"errors,",sum(bool(r["same_repaired_table"]) for r in results),"unchanged repaired tables")
