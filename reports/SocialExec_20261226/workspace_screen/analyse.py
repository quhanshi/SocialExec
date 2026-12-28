"""Generate a reproducible paired development audit without requesting inference."""
from collections import Counter, defaultdict
from statistics import correlation, fmean
from math import isclose
import csv
import json

from reports.SocialExec_20261220.p80.develop import development

from . import replay as r

OUT = r.OUT


def write(file, rows):
    with (OUT/file).open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def rank_corr(rows, key, truth):
    def ranks(key):
        values = [round(x[key],8) for x in rows]
        return [sum(v<w for v in values)+(values.count(w)+1)/2 for w in values]
    return round(correlation(ranks(key),ranks(truth)),5)


def metric(rows, field, truth):
    # Report all rank ties at the cutoff instead of allocating ambiguous seats by program ID.
    def top(key, n):
        values = [round(x[key],8) for x in rows]
        limit = sorted(values,reverse=True)[n-1]
        return {x["name"] for v,x in zip(values,rows) if v>=limit}
    best = top(truth,10)
    positive = {x["name"] for x in rows if x["A"] is not None and x["A"]>27}
    keep = {}
    for n in (10,16,32):
        selected = top(field,n)
        keep[n] = dict(count=len(selected),top10_overlap=len(best&selected),
                       qualified=len(positive&selected), includes_p03="p03" in selected)
    return dict(n=len(rows),rho=rank_corr(rows,field,truth),true_top10=len(best),qualified=len(positive),
                rank_p03=1+sum(round(x[field],8)>round(next(y[field] for y in rows if y["name"]=="p03"),8)
                               for x in rows),at=keep)


def screen_results():
    scores = r.screen()
    tasks = development()
    def balanced(seq):
        groups=defaultdict(list)
        for value,t in zip(seq,tasks,strict=True):
            groups[t["evaluated_seat"],t["other_roles"]].append(value)
        assert len(groups)==4
        return fmean(fmean(v) for v in groups.values())

    rows=[]
    observed=set()
    by_wave={}
    episodes = []
    for item in r.candidates():
        name,wave = item["name"],item["wave"]
        if wave not in by_wave:
            base = r.HERE/"waves"/wave
            data = r.read(base/"development.json")
            assert r.canonical(data)==r.read(base/"ranking.json")["runs"]
            by_wave[wave]=data
        records=by_wave[wave][name]
        assert all(x["pair"]==t["pair_key"] and not x["error"] for x,t in zip(records,tasks,strict=True))
        real=[int(x["score"]) for x in records]
        assert isclose(balanced(real),float(item["balanced"]))
        observed.add(tuple(x["actions"] for x in records))
        A = float(item["A"]) if item["A"] else None
        if A is not None:
            evaluated=r.read(r.HERE/"runs"/name/"A"/"result.json")
            assert evaluated["score"]==A and evaluated["text"]==27
        row=dict(name=name,wave=wave,real=balanced(real),A=A)
        for j,anchor in enumerate(r.ANCHORS):
            points=scores[name][12*j:12*(j+1)]
            row[anchor]=balanced(points)
            if name==anchor:
                assert points==real
        row["replay"]=fmean(row[k] for k in r.ANCHORS)
        rows.append(row)
        for idx,t in enumerate(tasks):
            episodes.append(dict(name=name,development_order=idx+1,seat=t["evaluated_seat"],
                            partner=t["other_roles"],real=real[idx],
                            **{k:scores[name][12*j+idx] for j,k in enumerate(r.ANCHORS)}))
    assert len(scores)==len(rows)==64
    for key in ("real","replay","A"):
        for row in rows:
            row[key+"_rank"] = (None if row[key] is None else
                1+sum(v[key] is not None and round(v[key],8)>round(row[key],8) for v in rows))
    rows.sort(key=lambda z:(z["replay_rank"],z["name"]))
    write("candidates.csv",rows)
    write("episodes.csv",episodes)
    A = [x for x in rows if x["A"] is not None]
    assert len(A)==57
    summary=dict(distinct_development=len(observed))
    for group,sel,truth in (("same",rows,"real"),("A",A,"A")):
        summary[group]={k:metric(sel,k,truth) for k in (*r.ANCHORS,"replay","real")}
        other=[x for x in sel if x["name"] not in r.ANCHORS]
        summary[group]["without_anchors"]=metric(other,"replay",truth)
    return rows,summary


def keep_top(rows, key, count):
    boundary=sorted((round(x[key],8) for x in rows),reverse=True)[count-1]
    return {x["name"] for x in rows if round(x[key],8)>=boundary}


def by_wave(rows):
    """Use the most recent previously generated trace set. No later trace in an earlier wave."""
    waves=list(dict.fromkeys(x["wave"] for x in r.candidates()))
    origin={x["name"]:waves.index(x["wave"]) for x in rows}
    assert [origin[k] for k in r.ANCHORS]==[2,6,7] and len(waves)==10
    histories=[h for k in r.ANCHORS for h in r.observations_for(k)]
    tasks=development()
    spans=(5,10,15,20,25,30,40,50)
    pool=[]
    for row in rows:
        past=[k for k in r.ANCHORS if origin[k]<origin[row["name"]]]
        if not past:
            continue
        anchor=past[-1]
        index=r.ANCHORS.index(anchor)*12
        section=slice(index,index+12)
        moves=r.probe(row["name"],histories,50)[section]
        sample=dict(name=row["name"],wave=row["wave"],anchor=anchor,real=row["real"],A=row["A"])
        for length in spans:
            groups=defaultdict(list)
            for seq,(role,_,opp),t in zip(moves,histories[section],tasks,strict=True):
                assert t["evaluated_seat"]==role
                reward=sum(1 if (a==int(b))==(role=="seeker") else -1
                           for a,b in zip(seq[:length],opp[:length],strict=True))
                groups[role,t["other_roles"]].append(reward)
            sample[length]=fmean(fmean(x) for x in groups.values())
        assert isclose(sample[50],row[anchor])
        pool.append(sample)
    assert len(pool)==49 and sum(x["A"] is not None for x in pool)==42
    total_pass={x["name"] for x in pool if (x["A"] or 0)>27}
    assert len(total_pass)==16
    details,all_lengths=[],[]
    for length in spans:
        kept=set()
        best_hits=first_hits=first_n=0
        for wave in waves[3:]:
            group=[x for x in pool if x["wave"]==wave]
            winner=keep_top(group,"real",1)
            first=keep_top(group,length,1)
            top=keep_top(group,length,(len(group)+1)//2)
            kept.update(top)
            best_hits+=int(bool(winner&top))
            first_hits+=int(bool(winner&first))
            first_n+=len(first)
            for x in group:
                key=x["name"]
                details.append(dict(wave=wave,anchor=x["anchor"],name=key,steps=length,
                                    voted_score=x[length],first=key in first,retained=key in top,
                                    actual_dev=x["real"],actual_best=key in winner,actual_A=x["A"]))
        all_lengths.append(dict(steps=length,offline_decisions=len(pool)*12*length,top_n=first_n,
                                top_winners=first_hits,kept=len(kept),winner_waves=best_hits,
                                A_known_retained=sum(x["name"] in kept and x["A"] is not None for x in pool),
                                A_positive_retained=len(kept&total_pass),A_missed=" ".join(sorted(total_pass-kept)),
                                P03="p03" in kept,rank_correlation=rank_corr(pool,length,"real")))
    write("by_wave.csv",details)
    write("lengths.csv",all_lengths)
    return all_lengths


def forecasts():
    rows=r.controlled()
    assert len(rows)==384
    matched=[x for x in rows if x["age"] in r.rhs.WINDOW]
    assert len(matched)==128
    write("forecasts.csv", matched)
    result=[]
    for noise in (None,0.1,0.3):
        for branch in ("stable","switch"):
            group=[x for x in matched if x["branch"]==branch and noise in (None,x["noise"])]
            assert set(Counter(x["pair"] for x in group).values())=={4}
            n=sum(s["direct"] is not None for s in group)
            result.append(dict(branch=branch,noise=noise,n=len(group),direct=n,correct=sum(x["correct"] or 0 for x in group),
                               **{key:round(fmean(x[key] for x in group),6) for key in
                                  ("mse","brier","neutral_mse","recent_mse","recent_brier")}))
    return result


def evidence():
    from socialrsi.experiments.socialexec_study import design
    selected, _=design.programs()
    summary={}
    for game,version in (("rhs","p03"),("ct","c5"),("hanabi","h22")):
        root = r.HERE/"runs/p03" if game=="rhs" else r.HERE.parent/"p79"/game/"v0"
        games=[]
        for stage in (("A","B","B2","C") if game=="rhs" else ("A","B","C")):
            base=root/stage
            traces=r.read(base/"trajectories.json")
            pairs=r.read(base/"pairs.json")
            meta=r.read(base/"result.json")
            assert meta["rows"]==r.canonical(pairs)
            if "games" in meta:
                assert meta["games"]==r.canonical(traces)
            for t,pair in zip(traces,pairs,strict=True):
                assert t["arm"]=="program" and t["program"]==selected[game]["sha256"]==meta["program"]
                assert all(t[k]==pair[k] for k in ("pair","score","opening"))
                assert t["moves_sha256"]==r.canonical(t["moves"])
                assert [x["move"] for x in t["reports"]]==t["moves"]
            games+=traces
        evidence=[x["evidence"] for g in games for x in g["reports"]]
        summary[game]=dict(program=version,episodes=len(games),actions=len(evidence),
                           fields=dict(Counter(k for x in evidence for k in x)))
    archive = OUT.parent.parent/"SocialExec_20261225/expanded_development"
    with (archive/"gap_program.csv").open(encoding="utf-8-sig") as f:
        cases=list(csv.DictReader(f))
    assert len(set(x["case"] for x in cases))==len(cases)==128
    assert Counter(x["budget"] for x in cases)=={"tight":64,"open":64}
    assert all(x["ends"]=="2" and (x["both"]=="True")== (x["saved"]=="2") for x in cases)
    summary["hanabi"]["both"]={b:sum(x["both"]=="True" for x in cases if x["budget"]==b)
                                for b in ("open","tight")}
    with (archive/"rhs_installs.csv").open(encoding="utf-8-sig") as f:
        changes=[x for x in csv.DictReader(f) if x["arm"]=="H" and x["installed"]=="True"
                 and x["past"] and float(x["past"])>0]
    assert all(0<int(x["next_n"])<=8 and int(x["next_delta"])==2*(int(x["next_win"])-int(x["next_loss"]))
               for x in changes)
    summary["rhs"]["positive_installs"]=dict(
        cases=len({x["case"] for x in changes}),count=len(changes),
        followup_wdl=[sum(int(x["next_delta"])>0 for x in changes),sum(int(x["next_delta"])==0 for x in changes),
                      sum(int(x["next_delta"])<0 for x in changes)])
    return summary


def main():
    rows,full=screen_results()
    data=dict(diagnostic=full,by_length=by_wave(rows),forecast=forecasts(),source=evidence())
    (OUT/"result.json").write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf8")
    print("Verified",len(rows),"programs, 49 chronological candidates, 16 controlled pairs, 3 frozen workspaces")


if __name__=="__main__":
    main()
