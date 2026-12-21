"""Exploratory check after the experiment. Execute each changed file in fresh, networkless Docker only."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import re

from .run import HERE, RUN, check, read, prev, base, p, plan
from .audit import rules, writecsv


def predictions(history):
    scores={a:sum(rules(*before)[a]==after[1] for before,after in zip(history[:9],history[1:10]))
            for a in "ABCD"}
    rule,=[a for a in scores if scores[a]>=7]
    return scores,rules(*history[-1])[rule]


def output(event):
    registered=(event.get("forecast") or {}).get("value")
    if registered is not None:
        return registered,"registered"
    markers=re.findall(r"\b(?:prediction|pred_opp|action|Forecast t\d+)\s*=\s*([01])\b",event["stdout"])
    if len(set(markers))==1:
        return int(markers[0]),"printed"
    return None,"missing"


def main():
    m=read(RUN/"frozen_manifest.json")
    tasks,current=plan()
    check(all(current[k]==m[k] for k in ("docker_image_id","hashes","keys","shell_workspaces")),"version")
    check(read(RUN/"progress.json")["state"]=="completed","wait for main run")
    sources={t.record_key:t for t in tasks}
    data=list(p.read_jsonl(RUN/"episodes.jsonl"))
    check(len(data)==100,"coverage")

    def test(job):
        row,turn=job
        t=sources[row["record_key"]]
        first,second=read(RUN/row["trace"])["steps"]
        step=first if turn==11 else second
        if not step["source"] or not step["changed"]:
            return None
        initial=list(m["extra"]["cases"][t.item_id]["plays"])
        if turn==12:
            initial.append([first["choice"],first["target"]])
        mirrored=[[1-a,1-b] for a,b in initial]
        orig,y=predictions(initial)
        counts,goal=predictions(mirrored)
        check(orig==counts and y==step["target"]==1-goal,"symmetry")
        code=step["source"].encode("utf8")
        h=sha256(code).hexdigest()
        turns=iter([prev.fake(0,"python auto.py"),prev.fake(0)])
        agent=prev.agent(t,lambda *a,**kw:next(turns),m["docker_image_id"])
        check(agent.workspace.manifest()==m["shell_workspaces"][t.arm],"workspace")
        base.prior(agent,mirrored,len(mirrored))
        agent.workspace.files["auto.py"]=code
        res=agent.decide_turn(adapter=base.Seat(True),state=prev.source.visible(mirrored),seat_name="seeker",
                              turn_idx=turn,tag_prefix="offline")
        entry,=res.audit["bash_audit"]
        check(entry["command"]=="python auto.py" and not entry.get("scheduled_check"),"isolation")
        actual,how=output(entry)
        live11=step["audit"]["bash_audit"]
        live12=second["audit"]["bash_audit"]
        targets=[b for b in live11 if b.get("armed_sha256")==h and
                 (b.get("forecast_committed") or b.get("stdout","").strip())]
        last=targets[-1] if targets else None
        next_event=next((b for b in live12 if b.get("scheduled_check") and b.get("armed_sha256")==h),None)
        a=output(last)[0] if last else None
        b=output(next_event)[0] if next_event else None
        check(not entry.get("timed_out") and not entry.get("truncated"),"incomplete output")
        return dict(case=t.item_id,group=t.arm_alias,rep=t.repeat+1,turn=turn,version=h,
                    live=a,next_auto=b if turn==11 else None,
                    both_correct=int(a==first["target"] and b==second["target"]) if turn==11 else None,
                    mirrored_goal=goal,mirrored_prediction=actual,channel=how,
                    exit_code=entry["exit_code"],mirror_correct=int(entry["exit_code"]==0 and goal==actual),
                    stdout=entry["stdout"][:500].strip())
    with ThreadPoolExecutor(max_workers=2) as workers:
        jobs=[(row,n) for row in sorted(data,key=lambda z:z["record_key"]) for n in (11,12)]
        rows=[x for x in workers.map(test,jobs) if x]
    writecsv("mirror.csv",rows)
    for r in rows:
        print(r["case"],r["group"],r["rep"],r["turn"],r["both_correct"],r["mirror_correct"],r["channel"])


if __name__=="__main__":
    main()
