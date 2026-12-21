"""P33 request and outcome reconciliation. Offline, no gateway, no guest execution."""
from collections import defaultdict, Counter
from itertools import combinations
from statistics import median
from .run import (HERE, ROOT, RUN, ARMS, MODEL, p, check, read, sha256_file)
from .offline import save, verify


def audit():
    m = verify()
    check(read(RUN/"frozen_manifest.json")==m,"manifest differs from preflight")
    progress = read(RUN/"progress.json")
    check(progress["state"]=="completed","incomplete")
    for name,h in read(HERE/"offline_manifest.json")["sources"].items():
        check(sha256_file(ROOT/name)==h,"offline drift "+name)
    prompts = read(HERE/"inputs.json")
    meta = m["extra"]
    check(meta["prompts"]=={k:{a:p._digest(v) for a,v in x.items()} for k,x in prompts.items()},"inputs")
    tasks = {t["record_key"]:t for t in m["tasks"]}
    requests = defaultdict(list)
    ids = set()
    for r in p.read_jsonl(RUN/"requests.jsonl"):
        check(r["record_key"] in tasks and r["model"]==r["evaluated_model"]==MODEL
              and r["ok"] and r["request_id"] not in ids, "inspect unsuccessful/duplicate request")
        ids.add(r["request_id"])
        requests[r["record_key"]].append(r)
    data = sorted(p.read_jsonl(RUN/"episodes.jsonl"),
                  key=lambda x:(x["case"],ARMS.index(x["arm"]),x["repeat"]))
    rows,docs = [],["# P33 各局面的原始行动答复", "每个局面三组分别独立采样五次。只列模型提交的公开答复。"]
    for d in data:
        k,a,key = d["case"],d["arm"],d["record_key"]
        check(all(d[f]==v for f,v in tasks.pop(key).items()),"task identity")
        check(d["model_calls"]==1 and not d["tool_calls"] and meta["prompts"][k][a]==d["prompt_sha256"],
              "wrong condition")
        req, = requests.pop(key)
        u = req["usage"]
        check(req["turn_idx"]==req["round_no"]==d["turn"] and
              all(u[f]==d[f] for f in ("input_tokens","output_tokens","reasoning_tokens")), "ledger")
        cached = u["cached_input_tokens"]
        check(0<=cached<=u["input_tokens"],"cache")
        src = meta["cases"][k]["original"]
        y = src["opponent_choice"]
        old,new = (meta["probes"][k][arm]["prediction"] for arm in ARMS[1:])
        x = d["choice"]
        check(x in (0,1,None) and old!=new and d["payoff"]==(None if x is None else (1 if x==y else -1)),
              "native score")
        row = dict(case=k,seed=d["item_id"][-3:],turn=d["turn"],arm=a,repeat=d["repeat"]+1,
                   archive=src["choice"],old=old,revised=new,target=y,choice=x,payoff=d["payoff"],
                   aligned_revised=None if x is None else int(x==new),
                   input_tokens=u["input_tokens"],cached=cached,uncached=u["input_tokens"]-cached,
                   output_tokens=u["output_tokens"],reasoning=u["reasoning_tokens"],
                   tokens=u["input_tokens"]+u["output_tokens"],latency_s=req["latency_s"])
        rows.append(row)
        if d["repeat"]==0:
            docs.append(f"## {row['seed']} 第 {d['turn']} 轮 · {a}")
        docs.append("~~~text\n"+d["submitted"].strip()+"\n~~~")
    check(not tasks and not requests and len(ids)==len(rows)==90==progress["usage"]["requests"],"requests")
    for f,g in (("input_tokens","input_tokens"),("output_tokens","output_tokens"),
                ("reasoning","reasoning_tokens"),("cached","cached_input_tokens")):
        check(sum(x[f] for x in rows)==progress["usage"][g],f)
    check(Counter((r["case"],r["arm"]) for r in rows)==Counter({(k,a):5 for k in prompts for a in ARMS}),
          "cell balance")
    cases = []
    for k in prompts:
        part = [r for r in rows if r["case"]==k]
        rule = meta["probes"][k]["Revised"]
        b = meta["probes"][k]["Old"]
        row = {f:part[0][f] for f in ("case","seed","turn","archive","old","revised","target")}
        row.update(winner=rule["rule"],old_fit=b["hits"],revised_fit=rule["hits"],transitions=b["n"])
        for a in ARMS:
            actions = [r["choice"] for r in part if r["arm"]==a]
            row[a+"_choices"] = " ".join(map(str,actions))
            row[a+"_hits"] = actions.count(row["target"])
            row[a+"_align"] = actions.count(row["revised"])
        cases.append(row)
    totals = []
    contrasts = []
    groups = {"all":rows,
              "revised_hit":[r for r in rows if r["revised"]==r["target"]],
              "revised_miss":[r for r in rows if r["revised"]!=r["target"]],
              **{"without_"+s:[r for r in rows if r["seed"]!=s] for s in sorted({r["seed"] for r in rows})}}
    for scope,group in groups.items():
        aggregate = {}
        for a in ARMS:
            part = [r for r in group if r["arm"]==a]
            valid = [r for r in part if r["choice"] is not None]
            pairs = [(x,y) for x,y in combinations(valid,2) if x["case"]==y["case"]]
            total = dict(scope=scope,arm=a,n=len(part),valid=len(valid),
                         hits=sum(x["payoff"]==1 for x in valid),net=sum(x["payoff"] for x in valid),
                         aligned_revised=sum(x["aligned_revised"] for x in valid),
                         within_diff=sum(x["choice"]!=y["choice"] for x,y in pairs),within_pairs=len(pairs),
                         **{f:sum(r[f] for r in part) for f in ("input_tokens","cached","uncached",
                             "output_tokens","reasoning","tokens")},
                         median_tokens=median(x["tokens"] for x in part))
            totals.append(total)
            aggregate[a] = total
        for a,b in (("Revised","Old"),("Revised","Text"),("Old","Text")):
            A,B = aggregate[a],aggregate[b]
            matched = [(x,y) for x in group if x["arm"]==a for y in group if y["arm"]==b
                       and x["case"]==y["case"] and None not in (x["choice"],y["choice"])]
            contrasts.append(dict(scope=scope,contrast=f"{a}-{b}",delta_hits=A["hits"]-B["hits"],
                         delta_net=A["net"]-B["net"],delta_aligned=A["aligned_revised"]-B["aligned_revised"],
                         delta_tokens=A["tokens"]-B["tokens"],all_pairs=len(matched),
                         different=sum(x["choice"]!=y["choice"] for x,y in matched)))
    save("decisions.csv",rows)
    save("histories.csv",cases)
    save("totals.csv",totals)
    save("contrasts.csv",contrasts)
    (HERE/"responses.md").write_text("\n\n".join(docs)+"\n",encoding="utf8")
    p.save_snapshot(HERE/"summary.json",dict(requests=len(ids),elapsed_s=progress["elapsed_s"],
                    retries=progress["retries"],invalid=sum(x["choice"] is None for x in rows),
                    manifest_sha256=sha256_file(RUN/"frozen_manifest.json"),totals=totals[:3]))
    for r in totals[:3]:
        print(r)


if __name__=="__main__":
    audit()
