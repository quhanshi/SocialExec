"""P66 paired analysis. Can be rerun using only the public research package."""
from __future__ import annotations

from collections import Counter
from statistics import fmean
import json

from .core import (HERE,BASE,GAMES,BATCHES,PRIOR,COUNTS,cases,canonical,digest,frozen,read,
                   save_table,sha256_file,table,work)
from .confirm import listed


def stats(rows):
    n=len(rows)
    return dict(n=n,text=fmean(x["text"] for x in rows),score=fmean(x["score"] for x in rows),
                delta=fmean(x["delta"] for x in rows),total_delta=sum(x["delta"] for x in rows),
                wins=sum(x["delta"]>0 for x in rows),ties=sum(x["delta"]==0 for x in rows),
                losses=sum(x["delta"]<0 for x in rows))


def compile_results():
    text={r["pair"]:r for r in table(BASE)}
    start={r["pair"]:r for r in table(HERE/"starting.csv")}
    assert set(text)==set(start)=={r["pair"] for r in cases()} and len(text)==40
    rows=[]
    proofs={}
    for game in GAMES:
        selected=read(HERE/"selected"/(game+".json"))
        name=selected["lock"]["name"]
        candidate=read(HERE/"candidates"/(name+".json"))
        assert candidate["passed"] and candidate["lock"]==selected["lock"]
        assert work(name).sha256==selected["lock"]["sha256"]
        assert not read(HERE/"checks"/(name+".json"))["error"]
        records={x["pair"]:x for x in candidate["rows"]}
        assert name==next(n for n in listed(game) if (HERE/"candidates"/(n+".json")).is_file()
                          and read(HERE/"candidates"/(n+".json"))["passed"])
        for c in cases():
            if c["game"]!=game:
                continue
            t,key=c["task"],c["pair"]
            r=records[key]
            path=HERE/"confirmations"/name/(canonical(key)[:16]+".json")
            e=read(path)
            assert e["pair"]==key and e["sha256"]==work(name).sha256 and e["package"]==canonical(selected)
            assert (e["text"],e["score"],e["end"])==(r["text"],r["score"],r["end"])
            assert len(e["turns"])==e["decisions"]==r["actions"]
            assert canonical([x["report"] for x in e["turns"]])==r["reports"]
            assert list(range(1,len(e["turns"])+1))==[x["turn"] for x in e["turns"]]
            assert e["batch"]==c["batch"] and r["pair"]==key
            ref=text[key]
            assert ref["opening"]==t["opening_sha256"]==r["opening"]
            assert ref["batch"]==c["batch"]+"_"+game
            assert r["text"]==c["text"]==float(ref["text"])==float(start[key]["text"])
            assert r["score"]-r["text"]==r["delta"] and not r["error"]
            proofs[key]=e
            rows.append(dict(game=game,batch=c["batch"],item=t["item_id"],seat=t["evaluated_seat"],
                other=t["other_roles"],seed=t["env_seed"],repeat=t["repeat"],pair=key,opening=r["opening"],
                name=name,sha256=r["sha256"],text=r["text"],start=float(start[key]["score"]),
                score=r["score"],delta=r["delta"],vs_start=r["score"]-float(start[key]["score"]),
                r18_script=float(ref["script"]),r18_agent=float(ref["candidate"]),end=r["end"],turns=r["actions"],
                proof=path.relative_to(HERE).as_posix()))
    assert len(rows)==len(proofs)==40
    return rows,proofs


def groups(rows):
    summaries=[]
    omitted=[]
    for game in GAMES:
        for i,batch in enumerate(BATCHES):
            group=[r for r in rows if r["game"]==game and r["batch"]==batch]
            assert len(group)==COUNTS[game][i]
            # Delete the whole board, seed or deal, including both seats in paired games.
            leave=[]
            for item in sorted(set(r["item"] for r in group)):
                values=stats([x for x in group if x["item"]!=item])
                leave.append(dict(game=game,batch=batch,omitted=item,**values))
            omitted+=leave
            base=stats(group)
            summaries.append(dict(game=game,batch=batch,name=group[0]["name"],**base,
                passed=base["total_delta"]>0,start=fmean(r["start"] for r in group),
                vs_start=fmean(r["vs_start"] for r in group),r18_script=fmean(r["r18_script"] for r in group),
                r18_agent=fmean(r["r18_agent"] for r in group),
                omit_low=min(x["delta"] for x in leave),omit_high=max(x["delta"] for x in leave),
                omit_positive=sum(x["total_delta"]>0 for x in leave),items=len(leave)))
    return summaries,omitted


def catalog():
    entries=[]
    for wave in sorted((HERE/"prompts").glob("*.json")):
        manifest=read(wave)
        for spec in manifest["tasks"]:
            raw=spec["record_key"]
            receipt=read(HERE/"receipts"/(raw+".json"))
            name=raw+"m" if (HERE/"formats"/(raw+"m.json")).exists() else raw
            dest=HERE/"candidates"/(name+".json")
            result=read(dest) if dest.exists() else {}
            game=spec["game"]
            check=HERE/"checks"/(name+".json")
            error=read(check)["error"] if check.exists() else ""
            scores=result.get("scores",{})
            if result.get("passed"):
                status="passed"
            elif scores:
                status="not_ahead"
            elif error:
                status="check_failed"
            elif receipt["issue"] and name==raw:
                status="invalid_generation"
            else:
                status="skipped_after_pass"
            entries.append(dict(name=name,wave=wave.stem,game=game,parent=spec["parent"],kind=spec["arm"],
                status=status,format_only=raw!=name,issue=(error or receipt["issue"] or "")[-180:].replace("\n"," "),
                sha256=work(name).sha256 if (HERE/"snapshots"/(name+".json")).exists() else "",
                evaluated=len(result.get("rows",[])),**{b:scores.get(b,{}).get("delta") for b in BATCHES}))
    return entries


def by_mechanism(rows,proofs):
    output=[]
    for r in rows:
        case=proofs[r["pair"]]
        steps=case["turns"]
        rec={k:r[k] for k in ("game","batch","item","seat","other","pair")}
        if r["game"]=="rhs":
            outcomes=[e["outcome"]["payoff"] for e in steps]
            assert sum(outcomes)==r["score"] and len(outcomes)==50
            rec.update(first10=sum(outcomes[:10]),last40=sum(outcomes[10:]),
                       deterministic=sum(e["report"]["evidence"].get("q") in (0,1) for e in steps))
        if r["game"]=="ct":
            rec["deal"]=int(r["end"]=="deal_accepted")
            rec["reply"]=steps[-1]["report"]["move"]["action"]
            rec["last_incoming_gain"]=steps[-1]["report"]["evidence"].get("incoming_gain")
        if r["game"]=="hanabi":
            actions=Counter(x["report"]["move"]["action_type"] for x in steps)
            missed=sum(x["lost_life"] for x in steps)
            rec.update(plays=actions["PLAY"],missed=missed,own_points=actions["PLAY"]-missed,
                       hints=actions["REVEAL_COLOR"]+actions["REVEAL_RANK"],discards=actions["DISCARD"],
                       critical_discards=sum(x["critical_discard"] for x in steps))
        output.append(rec)
    return output


def main():
    rows,proofs=compile_results()
    summary,leave=groups(rows)
    assert len(summary)==6 and all(r["passed"] for r in summary)
    contenders=catalog()
    save_table(HERE/"versions.csv",contenders)
    save_table(HERE/"pairs.csv",rows)
    save_table(HERE/"groups.csv",summary)
    save_table(HERE/"omit.csv",leave)
    save_table(HERE/"mechanisms.csv",by_mechanism(rows,proofs))
    result=dict(groups=summary,registered=len(contenders),episodes=len(rows),decisions=sum(r["turns"] for r in rows),
                verified_seconds=round(sum(x["elapsed_s"] for x in proofs.values()),3),
                screened_episodes=sum(x["evaluated"] for x in contenders),
                candidates=dict(Counter(x["status"] for x in contenders)),criteria_met=True)
    frozen(HERE/"summary.json",result)
    print({x["game"]+"."+x["batch"]:x["delta"] for x in summary},result["decisions"])


if __name__=="__main__":
    main()
