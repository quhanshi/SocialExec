"""Recompute the scorecard and exclusion list from frozen records. No inference or new games."""
from argparse import ArgumentParser
import re
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p67 import design as original
from reports.SocialExec_20261220.p79 import report as previous

from .audit import (ancestry, carried, check_result, check_trace, costs, runtime_check, verify_local_cache, wave_report)
from .author import HERE, ROOT, canonical, frozen, read, sha256_file
from .protocol import OLD, PRIOR, VALIDATION, next_validation, specs
from .progress import changes, local_comparison, totals
from .provenance import load_program
from .trial import baseline, path_for, screens


def exclusions():
    before=read(PRIOR/"holdout.json")
    after={game:dict(old) for game,old in before.items()}
    prior=set(before["rhs"]["exclude_from_formal_evaluation"])
    entered={}
    for stage in VALIDATION+("C",):
        if (HERE/"text"/stage/"preflight.json").exists():
            entered[stage]=sorted({t.item_id for _,t in specs(stage)})
    used=prior.union(*(set(items) for items in entered.values()))
    remaining=sorted({t.item_id for t in original.pool("rhs")}-used)
    assert len(remaining)==1 and used-prior=={"rhs_s08","rhs_s09"}
    after["rhs"]=dict(entered=entered,exclude_from_formal_evaluation=sorted(used),
                      remaining_count=len(remaining),remaining_items_sha256=canonical(remaining))
    return after


def package(name,stage):
    source=HERE/"programs"/(name+".json")
    return dict(version=name,benchmark="rhs",path=source.relative_to(ROOT).as_posix(),
                sha256=load_program(name).sha256,qualified_on=["A",stage],reference="C",
                file_sha256=sha256_file(source))


def lineage_rhs(name):
    history=[]
    seen=set()
    while name not in ("starter","rhs-r4"):
        assert name not in seen
        seen.add(name)
        request=read(HERE/"authors"/name/"request.json")
        job=read(HERE/"waves"/request["wave"]/"plan.json")["jobs"][name]
        source=job.get("source",job["base"])
        initial=read(HERE/"waves"/request["wave"]/"admissible.json")["candidates"][name]
        history.append(dict(name=name,phase=HERE.name,sha256=initial["workspace"],wave=request["wave"],
                            request=canonical(request),source=source,
                            response=canonical(read(HERE/"authors"/name/"response.json"))))
        name=source
    if name=="rhs-r4":
        history.extend(ancestry(name))
    return history


def divergence(program, competitor):
    """Describe only the shared prefix as same-history decisions."""
    assert program["pair"]==competitor["pair"] and program["opening"]==competitor["opening"]
    diffs=[i for i,(a,b) in enumerate(zip(program["moves"],competitor["moves"],strict=True)) if a!=b]
    if not diffs:
        assert program["score"]==competitor["score"] and program["info"]==competitor["info"]
        return dict(first="",changed=0,initial_delta=0,after_delta=0)
    i=diffs[0]
    assert program["info"][:i]==competitor["info"][:i]
    now=program["info"][i]["payoff"]-competitor["info"][i]["payoff"]
    later=sum(a["payoff"]-b["payoff"] for a,b in zip(program["info"][i+1:],competitor["info"][i+1:],strict=True))
    assert abs(now)==2 and program["score"]-competitor["score"]==now+later
    return dict(first=i+1,changed=len(diffs),initial_delta=now,after_delta=later)


def compare(name):
    matches=[]
    for stage,old in OLD.items():
        current=check_result(name,stage)
        past=previous.check_batch(PRIOR/"rhs/v9"/old/"result.json")
        frozen_pairs=read(PRIOR/"rhs/v9"/old/"pairs.json")
        program_pairs=read(path_for(name,stage)/"pairs.json")
        assert current["text"]==past["text"]
        played=read(path_for(name,stage)/"trajectories.json")
        mixed=read(PRIOR/"rhs/v9"/old/"trajectories.json")
        for row,prev,game,other in zip(program_pairs,frozen_pairs,played,mixed,strict=True):
            assert all(row[k]==prev[k] for k in ("pair","seat","other","opening","text","seed"))
            matches.append(dict(stage=stage,pair=row["pair"],item=row["item"],seat=row["seat"],
                          text=row["text"],model=row["score"],mixed=prev["score"],
                          vs_text=row["delta"],vs_mixed=row["score"]-prev["score"],
                          **divergence(game,other)))
    return matches


def actions(selected):
    """Observable mode accounting, and paired departures from text, R4 and the old hybrid."""
    name=selected["name"]
    roster=screens(selected["stage"])+(selected["stage"],"oldB","oldC","C")
    modes=[]
    deviations=[]
    for stage in roster:
        games=read(path_for(name,stage)/"trajectories.json")
        competitors={"text":baseline(stage)}
        if stage in OLD:
            versions={"mixed":"v9"}
            if stage=="A":
                versions["R4"]="v0"
            for label,v in versions.items():
                p=PRIOR/"rhs"/v/OLD[stage]
                previous.check_batch(p/"result.json")
                competitors[label]={x["pair"]:x for x in read(p/"trajectories.json")}
        for (_,t),game in zip(specs(stage),games,strict=True):
            reports=game["reports"]
            info=game["info"]
            assert len(reports)==len(info)==50 and game["pair"]==t.pair_key
            identifiers=dict(stage=stage,pair=t.pair_key,item=t.item_id,seat=t.evaluated_seat,other=t.other_roles)
            labels=[r["evidence"].get("mode","all") for r in reports]
            labels=[x if isinstance(x,str) and re.fullmatch(r"[a-zA-Z][\w-]{0,44}",x) else "other"
                    for x in labels]
            if name=="i06":
                for j,r in enumerate(reports):
                    e=r["evidence"]
                    assert e["n"]==j and 0<=e["c"]<=1 and 0<=e["q"]<=1 and 0<=e["p"]<=1
                    labels[j]="perfect" if e["m"]=="perfect" else "weighted"
                    if e["m"]=="perfect":
                        assert j>=4 and e["c"]==1 and e["q"]==1-r["move"]["action"]
            for mode in sorted(set(labels)):
                payoffs=[entry["payoff"] for i,entry in enumerate(info) if labels[i]==mode]
                modes.append(dict(**identifiers,mode=mode,n=len(payoffs),net=sum(payoffs),
                                  wins=payoffs.count(1),losses=payoffs.count(-1)))
            for label,episodes in competitors.items():
                old=episodes[t.pair_key]
                deviations.append(dict(**identifiers,against=label,model=game["score"],other_score=old["score"],
                                       delta=game["score"]-old["score"],**divergence(game,old)))
    assert sum(m["n"] for m in modes)==len(roster)*100 and len(deviations)==2*len(roster)+8
    return modes,deviations


def p03_behavior():
    """Read the scores reported before choosing an action, then count actual next-round hits."""
    q=read(HERE/"qualified.json")
    assert q["name"]=="p03" and q["stage"]=="B2"
    for stage in ("A","B","B2","oldB","oldC","C"):
        folder=path_for(q["name"],stage)
        first,second=read(folder/"pairs.json")
        assert first["seat"]=="hider" and second["seat"]=="seeker"
        hiding,seeking=read(folder/"trajectories.json")
        scores=[]
        net=random_net=0
        for decision,info in zip(hiding["reports"],hiding["info"],strict=True):
            e=decision["evidence"]
            if e["mode"]=="random":
                random_net+=info["payoff"]
                continue
            assert e["mode"]=="model" and e["pred"]!=decision["move"]["action"]
            assert 3<=e["total"]<=12 and .62<e["score"]<=1
            scores.append(e["score"])
            net+=info["payoff"]
        assert hiding["score"]==net+random_net
        hits=(len(scores)+net)//2
        assert 2*hits-len(scores)==net
        for i,decision in enumerate(seeking["reports"]):
            e=decision["evidence"]
            assert e["pred"]==decision["move"]["action"]
            if i<4:
                assert e["mode"]=="opening_prior" and e["n"]==i
            else:
                assert e["mode"]=="model" and e["model"]=="wsls_opp"
        yield dict(stage=stage,item=first["item"],repeat=first["repeat"],seed=first["seed"],
                   hider_score=hiding["score"],hider_forecasts=len(scores),
                   mean_recent_fit=round(mean(scores),6),hits=hits,hit_rate=round(hits/len(scores),6),
                   forecast_net=net,random_net=random_net,seeker_score=seeking["score"],
                   seeker_actions_sha256=seeking["moves_sha256"])


def phase_scores():
    """Compare opening and subsequent scores, keeping the two seats and references separate."""
    for p in sorted((HERE/"runs").glob("*/*/result.json")):
        name,stage=p.parent.relative_to(HERE/"runs").parts
        request=read(HERE/"authors"/name/"request.json")
        job=read(HERE/"waves"/request["wave"]/"plan.json")["jobs"][name]
        source=job.get("source")
        parent=path_for(source,stage)/"trajectories.json" if source else None
        rivals={"text":baseline(stage)}
        if parent and parent.is_file():
            rivals[source]={x["pair"]:x for x in read(parent)}
        for (_,task),episode in zip(specs(stage),read(p.parent/"trajectories.json"),strict=True):
            for other,by_key in rivals.items():
                prior=by_key[task.pair_key]
                changes=divergence(episode,prior)
                start=sum(i["payoff"] for i in episode["info"][:10])
                old=sum(i["payoff"] for i in prior["info"][:10])
                delta=episode["score"]-prior["score"]
                yield dict(name=name,stage=stage,item=task.item_id,seat=task.evaluated_seat,
                           against=other,first_ten=start,previous_first_ten=old,
                           opening_delta=start-old,later_delta=delta-start+old,
                           total_delta=delta,**changes)


def verify_gates():
    runtime=runtime_check()
    q=read(HERE/"qualified.json")
    name=q["name"]
    stage=q["stage"]
    assert q["runtime"]==canonical(runtime) and next_validation() is None
    assert q["program"]==load_program(name).sha256
    assert all(check_result(name,s)["positive"] for s in screens(stage))
    waves={p.parent.name:wave_report(p.parent.name) for p in sorted((HERE/"waves").glob("*/plan.json"))}
    traces={}
    used=VALIDATION[:VALIDATION.index(stage)+1]
    all_runs=set()
    for current in used+("C",):
        folder=HERE/"gates"/current
        info=read(folder/"candidate.json")
        assert info["stage"]==current and info["cases"]==canonical([r for r,_ in specs(current)])
        assert read(HERE/"text"/current/"preflight.json")["candidate"]==canonical(info)
        if current!="C":
            for w in waves:
                if (folder/(w+".json")).exists():
                    tr=check_trace(w,current)
                    traces[current+"/"+w]=tr["winner"]
                    all_runs.update((i["name"],i["stage"]) for i in tr["attempts"])
            assert traces[current+"/"+info["wave"]]==info["name"]
        answer=check_result(info["name"],current)
        all_runs.add((info["name"],current))
        assert answer==read(folder/"outcome.json") and answer["program"]==info["program"]
        if current==stage:
            assert answer["positive"] and q==dict(**info,result=canonical(answer))
        elif current=="C":
            assert answer["reference_only"] and info["qualified"]==canonical(q)
            assert info["program"]==q["program"] and info["name"]==name
            assert info["historical"]=={s:canonical(check_result(name,s)) for s in ("oldB","oldC")}
            all_runs.update((name,s) for s in ("oldB","oldC"))
            assert read(HERE/"stopped.json")==dict(name=name,program=q["program"],
                       qualified=canonical(q),reference=canonical(answer))
        else:
            assert not answer["positive"] and info["program"]!=q["program"]
    assert all_runs=={tuple(p.parent.relative_to(HERE/"runs").parts) for p in (HERE/"runs").glob("*/*/result.json")}
    assert set(used+("C",))=={p.parent.name for p in (HERE/"text").glob("*/episodes.json")}
    assert {key.split("/")[1] for key in traces}==set(waves)
    return q,waves,traces


def card(game,record,pairs,origin):
    w=sum(r["delta"]>0 for r in pairs)
    l=sum(r["delta"]<0 for r in pairs)
    assert len(pairs)==len({r["pair"] for r in pairs})
    assert all(abs(mean(r[k] for r in pairs)-record[k])<1e-8 for k in ("score","text","delta"))
    return dict(game=game,version=record.get("version") or record["name"],origin=origin,
                stage=record["stage"],role="reference" if record["stage"]=="C" else "qualify",
                n=len(pairs),score=record["score"],text=record["text"],delta=record["delta"],
                wtl=f"{w}/{len(pairs)-w-l}/{l}",positive=record["positive"],program=record["program"])


def screening_counts(stage):
    """A pair of identical action sequences on a fixed panel counts as one observed behavior."""
    counts={}
    for panel in screens(stage):
        by_actions={}
        attempts=positives=0
        for path in sorted((HERE/"runs").glob("*/"+panel+"/result.json")):
            episodes=read(path.parent/"trajectories.json")
            key=tuple(e["moves_sha256"] for e in episodes)
            delta=read(path)["delta"]
            assert by_actions.setdefault(key,delta)==delta
            attempts+=1
            positives+=int(delta>0)
        counts[panel]=dict(attempts=attempts,positive=positives,distinct=len(by_actions),
                           positive_distinct=sum(d>0 for d in by_actions.values()))
    return counts


def compute(check_logs=False):
    q,waves,traces=verify_gates()
    name=q["name"]
    stage=q["stage"]
    selected,lineage,rows={},{},[]
    for game in ("ct","rhs","hanabi"):
        if game=="rhs":
            selected[game]=package(name,stage)
            lineage[game]=lineage_rhs(name)
            assert lineage[game][0]["sha256"]==q["program"]
            for s in ("A",stage,"C"):
                rows.append(card(game,check_result(name,s),read(path_for(name,s)/"pairs.json"),"P80"))
        else:
            selected[game],lineage[game],results=carried(game)
            for rec in results:
                pairs=read(PRIOR/game/"v0"/rec["stage"]/"pairs.json")
                rows.append(card(game,rec,pairs,"P79"))
    comparison=compare(name)
    usage=costs(check_logs)
    assert len(rows)==9 and all(r["positive"] for r in rows if r["role"]=="qualify")
    audit=dict(waves=waves,traces=traces,screening=screening_counts(stage),selected=canonical(selected),lineage=lineage,
               qualified=canonical(q),stopped=canonical(read(HERE/"stopped.json")),comparison=canonical(comparison),
               scorecard=canonical(rows),expenses=canonical(usage))
    return {"selected":selected,"holdout":exclusions(),"audit":audit,"usage":usage},rows,comparison


def catalog():
    """One record per model reply, including candidates rejected before scoring."""
    items=[]
    for plan in (HERE/"waves").glob("*/plan.json"):
        jobs=read(plan)["jobs"]
        tested=read(plan.parent/"admissible.json")["candidates"]
        for row in read(plan.parent/"ranking.json")["rows"]:
            name=row["name"]
            job=jobs[name]
            check=HERE/"authors"/name/"check.json"
            error=tested[name]["error"] or ""
            if check.exists() and not read(check)["passed"]:
                error="Self-test failed"
            if not error and not row["eligible"]:
                error="Invalid development episode"
            assert bool(error)!=row["eligible"]
            entry=dict(name=name,wave=plan.parent.name,parent=job.get("source",job["base"]),
                       histories=job.get("feedback_source","i06" if plan.parent.name=="feedback" else ""),
                       forecast_source=job.get("forecast_source",""),
                       eligible=row["eligible"],error=error,rank=row["rank"] or "",
                       balanced=row.get("balanced",""),mean=row.get("mean",""),valid=row["valid"])
            for panel in ("A",*VALIDATION,"C"):
                score=path_for(name,panel)/"result.json"
                if score.exists():
                    entry[panel]=read(score)["score"]
            items.append(entry)
    return sorted(items,key=lambda r:r["name"])


def wave_totals(records):
    for w in dict.fromkeys(r["wave"] for r in records):
        group=[r for r in records if r["wave"]==w]
        result=dict(wave=w,submitted=len(group),eligible=sum(r["eligible"] for r in group),
                    development_games=sum(len(rs) for rs in read(HERE/"waves"/w/"development.json").values()),
                    best_balanced=max((r["balanced"] for r in group if r["eligible"]),default=""))
        for s in ("A","B"):
            names=[r["name"] for r in group if s in r]
            versions=[read(path_for(n,s)/"result.json") for n in names]
            actions={tuple(t["moves_sha256"] for t in read(path_for(n,s)/"trajectories.json")) for n in names}
            result.update({s+"_played":len(names),s+"_unique":len(actions),
                           s+"_positive":sum(v["positive"] for v in versions),
                           s+"_best":max((v["score"] for v in versions),default="")})
        yield result


def report(write=False,check_logs=False):
    files,rows,comparison=compute(check_logs)
    if check_logs:
        print("Verified episode caches",verify_local_cache())
    winner=load_program(files["selected"]["rhs"]["version"])
    for filename,body in winner.export()["files"].items():
        path=HERE/"source"/(filename+".txt")
        if write and not path.exists():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(body.encode())
        assert path.read_bytes()==body.encode()
    for name,value in files.items():
        path=HERE/(name+".json")
        if write:
            frozen(path,value)
        assert read(path)==value
    details=list(changes())
    records=catalog()
    modes,deviations=actions(read(HERE/"qualified.json"))
    attempts=[]
    for p in sorted((HERE/"runs").glob("*/A/result.json")):
        name=p.parent.parent.name
        wave=read(HERE/"authors"/name/"request.json")["wave"]
        ranking=read(HERE/"waves"/wave/"ranking.json")
        rank=ranking["order"].index(name)+1
        for stage in ("A",)+VALIDATION:
            folder=path_for(name,stage)
            if not (folder/"result.json").exists():
                continue
            result=check_result(name,stage)
            games=read(folder/"pairs.json")
            fresh=stage!="A" and read(HERE/"gates"/stage/"candidate.json")["name"]==name
            attempts.append(dict(wave=wave,name=name,rank=rank,stage=stage,fresh=fresh,
                                 **{g["seat"]:g["score"] for g in games},
                                 **{k:result[k] for k in ("score","text","delta","positive")}))
    for name,content in (("scorecard",rows),("matched",comparison),("dev_changes",details),
                         ("modes",modes),("divergences",deviations),
                         ("behavior",list(p03_behavior())),
                         ("candidates",records),("waves",list(wave_totals(records))),
                         ("phases",list(phase_scores())),
                         ("i06_diagnostic",list(local_comparison())),
                         ("dev_totals",list(totals(details))),("attempts",attempts)):
        path=HERE/(name+".csv")
        if write and not path.exists():
            save_table(path,content)
        keys=list(dict.fromkeys(k for row in content for k in row))
        assert table(path)==[{k:str(r.get(k,"")) for k in keys} for r in content]
    for row in rows:
        print(row["game"],row["version"],row["stage"],row["score"],row["text"],row["wtl"])
    print("Matched difference vs prior mixed:",mean(r["vs_mixed"] for r in comparison))
    print("P80",files["usage"]["total"])


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--write",action="store_true")
    p.add_argument("--check-logs",action="store_true")
    report(**vars(p.parse_args()))
