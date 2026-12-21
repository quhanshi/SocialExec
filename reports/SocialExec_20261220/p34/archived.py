"""Separate P30 cross-check. Score already archived actions, without calling a model or running any scripts."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from reports.SocialExec_20261220.audit import csv_report
from .run import ROOT, HERE, check, p, read


def score(job):
    batch,key,anchor = job
    origin = ROOT/"runs/prefix"/batch
    m = read(origin/"frozen_manifest.json")
    spec = m["extra"]["cases"][key]
    trace = read(origin/"transcripts"/f"{key}-SocialExecV3-0.json")
    check(trace["record_key"] in m["keys"] and spec["rule"] is None,"archived natural history")
    _,item,seat,other,arm,_ = anchor.split(":")
    directory = ROOT/"runs/rhs/rhs_acc1c2_screen_p2"
    frozen = read(directory/"frozen_manifest.json")
    source, = [r for r in frozen["tasks"] if (r["item_id"],r["evaluated_seat"],r["other_roles"],r["arm_alias"])==
               (item,seat,other,arm)]
    rows = []
    check(key==item[-3:] and len(trace["steps"])==2 and len(spec["plays"])==10,"episode")
    with p.replay(source,[]) as (adapter,state):
        for a,b in spec["plays"]:
            move = p._recorded_action(adapter,state,seat,{"seeker_action":a})
            check(p.branch(adapter,state,move)["opponent_choice"]==b,"public history")
        for t in trace["steps"]:
            n = t["turn"]
            system,msgs = adapter.render_turn_prompt(state,seat)
            check(t["first"]["user"].startswith(msgs[0]["content"]) and state.round_no==n,"visible history")
            check(t["first"]["system"].startswith(system) and
                  ("create and run a reusable auto.py" in t["first"]["system"])==(n==11),"prompt scope")
            a = t["choice"]
            result = p.branch(adapter,state,p._recorded_action(adapter,state,seat,{"seeker_action":a}))
            y = result["opponent_choice"]
            check((n==11 and t["target"]==y) or (n==12 and t["target"] is None),"target drift")
            f = t["audit"].get("forecast") or {}
            if f:
                check(f["cursor"]==n-1 and sha256(t["source"].encode()).hexdigest()==f["version"],
                      "registration version")
            events = t["audit"]["bash_audit"]
            auto = next((e for e in events if e.get("scheduled_check")),{})
            rows.append(dict(batch=batch,seed=key,opponent=other,turn=n,choice=a,target=y,payoff=result["payoff"],
                             forecast=f.get("value"),forecast_hit=int(f["value"]==y) if f else None,
                             auto_delivered=int(bool(auto.get("result_delivered") and auto.get("armed_sha256")
                                                     and auto["exit_code"]==0)),
                             repeat_program=int(n==12 and t["source"] is not None and
                                                t["source"]==trace["steps"][0]["source"]),
                             candidates=len(f.get("candidates",{})),first_turn_program_required=1))
    return rows


def main():
    meta = read(ROOT/"runs/prefix/socialexec_revision_p26/frozen_manifest.json")
    jobs = [(batch,spec["anchor"].split(":")[1][-3:],spec["anchor"])
            for batch in ("socialexec_review_p30","socialexec_review_p30_recheck")
            for spec in meta["extra"]["cases"].values()]
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = [r for group in pool.map(score,jobs) for r in group]
    check(len(rows)==12,"coverage")
    csv_report(HERE/"p30_native.csv",rows)
    print("Replayed six archived P30 windows. No external calls.")


if __name__=="__main__":
    main()
