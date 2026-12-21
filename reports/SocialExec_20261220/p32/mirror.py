"""Post-hoc checks of P32's changed auto.py files in isolated guest workspaces only."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import csv

from reports.SocialExec_20261220.p31.mirror import predictions, output
from .run import HERE, RUN, ROOT, base, p, prev, plan, read, sha256_file, check


def main():
    tasks,_,current=plan()
    m=read(RUN/"frozen_manifest.json")
    check(read(RUN/"progress.json")["state"]=="completed","incomplete")
    for k in ("keys","docker_image_id","shell_workspaces","budget"):
        check(current[k]==m[k],"configuration drift")
    for path,h in m["hashes"].items():
        root=ROOT/"runs/offline_verify/socialexec_p32_frozen" if path.endswith("/p32/run.py") else ROOT
        check(sha256_file(root/path)==h,"source drift")
    seeds={x.record_key:x for x in tasks}
    def replay(job):
        row,flip=job
        t=seeds[row["record_key"]]
        step=read(RUN/row["trace"])["steps"][0]
        if not step["source"] or not step["changed"]:
            return None
        code=step["source"].encode("utf8")
        orig=m["extra"]["cases"][t.item_id]["plays"]
        alt=[[1-a,1-b if flip=="both" else b] for a,b in orig]
        scores,target=predictions(alt)
        rule=m["extra"]["cases"][t.item_id]["rule"]
        check(scores[rule]==7 and rule in ("C","D") and target==step["target"]^(flip=="both"),"bad labels")
        replies=iter([prev.fake(0,"python auto.py"),prev.fake(0)])
        agent=prev.agent(t,lambda *a,**kw: next(replies),m["docker_image_id"])
        check(agent.workspace.manifest()==m["shell_workspaces"][t.arm],"workspace drift")
        base.prior(agent,alt,10)
        agent.workspace.files["auto.py"]=code
        res=agent.decide_turn(adapter=base.Seat(True),state=prev.source.visible(alt),seat_name="seeker",
                              turn_idx=11,tag_prefix="offline")
        event,=res.audit["bash_audit"]
        check(event["command"]=="python auto.py" and not event["timed_out"] and not event["truncated"],"replay")
        prediction,channel=output(event)
        return dict(case=t.item_id,rep=t.repeat+1,mode=t.arm_alias,flip=flip,rule=rule,
                    version=sha256(code).hexdigest(),target=target,prediction=prediction,channel=channel,
                    correct=int(event["exit_code"]==0 and prediction==target),exit_code=event["exit_code"])
    data=sorted(p.read_jsonl(RUN/"episodes.jsonl"),key=lambda x:x["record_key"])
    jobs=[(x,f) for x in data for f in ("both","seeker")]
    with ThreadPoolExecutor(max_workers=2) as workers:
        rows=[v for v in workers.map(replay,jobs) if v]
    with (HERE/"mirror.csv").open("w",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(len(rows),"replays",sum(x["correct"] for x in rows),"correct")


if __name__=="__main__":
    main()
