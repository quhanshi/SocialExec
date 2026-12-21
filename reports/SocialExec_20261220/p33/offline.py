"""No gateway. Verify fixed-history scores and replay deterministic policies in native RHS."""
from concurrent.futures import ThreadPoolExecutor
import csv
from time import monotonic

from .run import (HERE, ROOT, RUN, P2, check, read, p, sha256_file, forecast, games, selection)


def save(filename, rows):
    with (HERE/filename).open("w",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def verify():
    m = read(RUN/"preview_manifest.json")
    for path,h in m["hashes"].items():
        check(sha256_file(ROOT/path)==h,"changed "+path)
    chosen = selection()[0]
    check(chosen==m["extra"]["selection"],"selection")
    check(read(P2/"frozen_manifest.json")["upstream"]==m["upstream"]["rhs"],"upstream")
    return m


def fixed(m):
    rows = []
    for name,events,_ in games():
        for j in range(12,50):
            key = f"{name}:{j+1}"
            f = forecast([(v["seeker_action"],v["hider_action"]) for v in events[:j]])
            x = events[j]
            y = x["hider_action"]
            played = x["seeker_action"]
            check(x["eval_payoff"]==(1 if y==played else -1) and x["round"]==j+1,"archive score")
            pick = key in m["extra"]["selection"]
            if pick:
                check(all(m["extra"]["probes"][key][a]["prediction"]==f[a] for a in ("Old","Revised"))
                      and y==m["extra"]["cases"][key]["original"]["opponent_choice"],"native and guest")
            rows.append(dict(case=key,seed=name.split(":")[1][-3:],opponent=name.split(":")[3],turn=j+1,
                       selected=int(pick),unique=int(f["unique"]),disagree=int(f["Old"]!=f["Revised"]),
                       winner=f["winner"],**f["hits"],archive=played,old=f["Old"],revised=f["Revised"],
                       target=y,archive_hit=int(played==y),old_hit=int(f["Old"]==y),revised_hit=int(f["Revised"]==y)))
    check(len(rows)==228 and sum(x["selected"] for x in rows)==6,"fixed size")
    totals = []
    scopes = dict(all=rows,disagree=[x for x in rows if x["disagree"]],
                  unique_disagree=[x for x in rows if x["disagree"] and x["unique"]],
                  sampled=[x for x in rows if x["selected"]])
    for s,group in scopes.items():
        for opp in ("WSLS","ToM2"):
            for seed in ("all","s03","s04","s05"):
                subset = [x for x in group if x["opponent"]==opp and seed in ("all",x["seed"])]
                if not subset:
                    continue
                totals.append(dict(scope=s,opponent=opp,seed=seed,n=len(subset),
                               **{k:sum(x[k] for x in subset) for k in ("archive_hit","old_hit","revised_hit")},
                               fixed=sum(x["revised_hit"]>x["old_hit"] for x in subset),
                               broken=sum(x["revised_hit"]<x["old_hit"] for x in subset),
                               vs_archive_gain=sum(x["revised_hit"]>x["archive_hit"] for x in subset),
                               vs_archive_loss=sum(x["revised_hit"]<x["archive_hit"] for x in subset)))
    save("fixed.csv",rows)
    save("fixed_totals.csv",totals)


def rollout(job):
    name,expected,path,policy = job
    item = name.split(":")[1]
    opp = name.split(":")[3]
    trace = read(path)
    source, = [r for r in read(P2/"frozen_manifest.json")["tasks"] if r["record_key"]==trace["record_key"]]
    check(source["item_id"]==item and source["evaluated_seat"]=="seeker" and opp==source["other_roles"],
          "source")
    rows = []
    with p.replay(source,expected[:12]) as (adapter,state):
        opening = sum(e["eval_payoff"] for e in expected[:12])
        check(opening==state.cumulative_payoff,"opening score")
        for t in range(13,51):
            view = adapter.seat_view(state,"seeker")
            history = [(r["my_choice"],r["opponent_choice"]) for r in view.extra_visible["history"]]
            check(len(history)==t-1 and view.round_no==t, "turn mismatch")
            f = forecast(history)
            a = expected[t-1]["seeker_action"] if policy=="Archive" else f[policy]
            move = p._recorded_action(adapter,state,"seeker",{"seeker_action":a})
            out = p.branch(adapter,state,move)
            y = out["opponent_choice"]
            check(out["payoff"]==(1 if a==y else -1) and out["terminal"]==(t==50),"payoff")
            if policy=="Archive":
                check(state.events[t-1]==expected[t-1],"original environment drift")
            rows.append(dict(seed=item[-3:],opponent=opp,policy=policy,turn=t,
                             history_sha256=p._digest(history),rule={"Archive":"","Old":"B","Revised":f["winner"]}[policy],
                             choice=a,target=y,payoff=out["payoff"],cumulative=state.cumulative_payoff-opening))
        check(rows[-1]["cumulative"]==sum(x["payoff"] for x in rows)==out["terminal_score"]-opening
              and state.events[-1]["zero_sum_ok"],"terminal")
        if policy=="Archive":
            check(state.events==trace["events"],"archive terminal drift")
    return rows


def main():
    start = monotonic()
    m = verify()
    fixed(m)
    scope = [(*g,a) for g in games() for a in ("Archive","Old","Revised")]
    rows,totals = [],[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for group in pool.map(rollout,scope):
            rows.extend(group)
            g = group[0]
            totals.append(dict(seed=g["seed"],opponent=g["opponent"],policy=g["policy"],
                          **{f"net_{n}":group[n-1]["cumulative"] for n in (5,10,20,38)},
                          hits=sum(r["payoff"]==1 for r in group)))
    check(len(rows)==684,"coverage")
    seen = {}
    for x in rows:
        key = (x["seed"],x["opponent"],x["history_sha256"])
        check(seen.setdefault(key,x["target"])==x["target"],"simultaneous move mismatch")
    save("rollouts.csv",rows)
    save("rollout_totals.csv",totals)
    files = [HERE/name for name in ("run.py","offline.py","PLAN.md","ROLLOUT_PLAN.md","fixed.csv",
             "fixed_totals.csv","rollouts.csv","rollout_totals.csv","inputs.json")]
    files.extend([RUN/"preview_manifest.json",P2/"frozen_manifest.json"])
    p.save_snapshot(HERE/"offline_manifest.json",dict(sources={v.relative_to(ROOT).as_posix():sha256_file(v)
                    for v in files},scores=totals))
    print("228 fixed histories and 18 native continuations verified.",round(monotonic()-start,1),"s.")


if __name__=="__main__":
    main()
