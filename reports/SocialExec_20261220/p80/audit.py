"""Offline provenance and selection checks. Only P80 candidate text is parsed, never imported."""
from decimal import Decimal
from pathlib import Path

from reports.SocialExec_20261220.p65.design import digest
from reports.SocialExec_20261220.p66 import generate, revise
from reports.SocialExec_20261220.p66.core import table, work
from reports.SocialExec_20261220.p67.text import filename
from reports.SocialExec_20261220.p79 import report as previous

from .author import (HERE, MAX_TOKENS, MODEL, ROOT, RUN, canonical, ledger, manifest,
                     prompt, read, sha256_file, starter)
from .develop import development, grade
from .protocol import PRIOR, seal, specs
from .provenance import load_program, rebuild
from .trial import baseline, candidate_order, path_for, screens, select, summarize


def ancestry(name):
    """P65 receipts bind snapshots. P66 full sources and edits can also be reconstructed."""
    history=[]
    while name:
        p65=HERE.parent/"p65"
        p66=HERE.parent/"p66"
        ws=work(name)
        assert ws.export()["files"]["auto.py"]==starter()["auto.py"]
        is_old=(p65/"snapshots"/(name+".json")).is_file()
        root=p65 if is_old else p66
        fix=p66/"formats"/(name+".json")
        key=read(fix)["source"] if fix.exists() else name
        receipt=read(root/"receipts"/(key+".json"))
        assert receipt["model"]==MODEL and receipt["max_tokens"]==MAX_TOKENS
        assert receipt["reasoning_effort"]=="low" and receipt["finish_reason"]=="stop"
        note=read(fix) if fix.exists() else receipt
        assert ws.sha256==note["sha256"]
        wave=read(root/"prompts"/(receipt["wave"]+".json"))
        job,=(x for x in wave["model_requests" if is_old else "tasks"] if x["record_key"]==key)
        assert digest(wave["system"]+"\n"+job["user"])==receipt["prompt_sha256"]
        assert all(k not in job["user"].lower() for k in ("r18","pair_key","other_roles","env_seed"))
        history.append(dict(name=name,phase=root.name,sha256=ws.sha256,arm=receipt["arm"],
                            receipt=canonical(receipt)))
        parent=receipt["parent"]
        if is_old:
            if parent:
                prev=read(root/"receipts"/(parent+".json"))
                assert receipt["parent_sha256"]==(prev["sha256"] or prev["raw_sha256"])
                if prev["sha256"] is None:
                    assert prev["finish_reason"]=="length"
                    assert digest((root/"incomplete"/(parent+".txt")).read_bytes().decode())==prev["raw_sha256"]
                    history[-1]["incomplete_parent"]=parent
                    break
        else:
            base=work(parent)
            assert receipt["parent_sha256"]==base.sha256
            raw=(root/"raw"/(key+".txt")).read_bytes().decode()
            assert digest(raw)==receipt["raw_sha256"]
            if fix.exists():
                assert note["raw_sha256"]==receipt["raw_sha256"] and receipt["issue"]=="Missing @@END"
                raw=raw.rstrip()+"\n@@END"
            if receipt["arm"]=="model_edit":
                assert wave["system"]==revise.SYSTEM
                child,edits=revise.apply(base,raw)
                assert edits==read(root/"edits"/(key+".json"))
            else:
                assert wave["system"]==generate.SYSTEM
                child=generate.parse(raw,base)
            assert child==ws
        name=parent
    return history


def carried(game):
    entry=read(PRIOR/"selected.json")[game]
    assert game in ("ct","hanabi") and entry["version"]=="v0"
    assert entry["file_sha256"]==sha256_file(ROOT/entry["path"])
    lineage=ancestry(Path(entry["path"]).stem)
    assert lineage[0]["sha256"]==entry["sha256"]
    results=[previous.check_batch(PRIOR/game/"v0"/s/"result.json") for s in "ABC"]
    previous.validate_stop(game,results,True)
    assert all(r["program"]==entry["sha256"] for r in results)
    return entry,lineage,results


def wave_report(wave):
    folder=HERE/"waves"/wave
    plan=read(folder/"plan.json")
    jobs=plan["jobs"]
    assert plan==manifest(wave,jobs,{k:prompt(v) for k,v in jobs.items()})
    results=read(folder/"versions.json")["records"]
    candidates=read(folder/"admissible.json")["candidates"]
    order=candidate_order(wave)
    dev=read(folder/"development.json")
    rows={r["name"]:r for r in read(folder/"ranking.json")["rows"]}
    assert set(jobs)==set(results)==set(candidates)==set(rows)
    eligible=[]
    for name,job in jobs.items():
        packet=read(HERE/"authors"/name/"response.json")
        assert results[name]["source"]==canonical(packet)
        assert packet["stamp"]==plan["inputs"][name]
        assert rows[name]["base"]==job["base"] and rows[name]["program"]==candidates[name]["workspace"]
        if not candidates[name]["workspace"]:
            try:
                rebuild(packet)
            except (SyntaxError,ValueError,TypeError) as e:
                assert candidates[name]["error"]==str(e)[:170]
            else:
                raise AssertionError("A parseable program was excluded")
            assert name not in dev
            continue
        p=load_program(name)
        check=read(HERE/"authors"/name/"check.json")
        registered=read(HERE/"development.json")
        assert check["stamp"]==canonical([name,p.sha256,development()[0],registered])
        assert check["passed"]==rows[name]["checks"]==(name in dev)
        if not check["passed"]:
            continue
        for item,t in zip(dev[name],development(),strict=True):
            assert item["stamp"]==canonical([name,p.sha256,t,registered])
            assert (item["pair"],item["seat"],item["other"])==(t["pair_key"],t["evaluated_seat"],t["other_roles"])
            if not item["error"]:
                assert len(item["actions"])==50 and set(item["actions"])<={"0","1"}
                assert item["end"]=="completed_50_rounds"
        g=grade(dev[name])
        if g:
            assert rows[name]["balanced"]==float(g[0]) and rows[name]["worst"]==float(g[1])
            assert rows[name]["rank"]==order.index(name)+1
            eligible.append(name)
    assert set(eligible)==set(order)
    return dict(total=len(jobs),compiled=sum(bool(v["workspace"]) for v in candidates.values()),
                eligible=len(eligible),games=sum(map(len,dev.values())),order=order)


def runtime_check():
    assert __debug__
    r=read(HERE/"runtime.json")
    dev=read(HERE/"development.json")
    assert r==dict(protocol=canonical(seal()),dev=canonical(dev),trial=sha256_file(HERE/"trial.py"))
    for k,filename in (("plan","PLAN.md"),("code","develop.py"),("verifier","provenance.py"),
                       ("author","author.py")):
        assert dev[k]==sha256_file(HERE/filename)
    assert dev["cases"]==canonical(development()) and dev["runner"]==canonical(read(PRIOR/"protocol.json"))
    return r


def check_result(name,stage):
    folder=path_for(name,stage)
    games=read(folder/"trajectories.json")
    rows,answer=summarize(name,stage,load_program(name).sha256,games,baseline(stage))
    assert read(folder/"pairs.json")==rows and read(folder/"result.json")==answer
    assert table(folder/"pairs.csv")==[{k:str(v) for k,v in row.items()} for row in rows]
    return answer


def check_trace(wave,stage):
    failed={read(HERE/"gates"/s/"candidate.json")["program"] for s in screens(stage)[1:]}
    order=[n for n in candidate_order(wave) if load_program(n).sha256 not in failed]
    winner,attempts=select(order,stage,check_result)
    trace=dict(ordered=order,attempts=attempts,winner=winner)
    folder=HERE/"gates"/stage
    assert read(folder/(wave+".json"))==trace
    if winner:
        assert read(folder/"candidate.json")==dict(name=winner,wave=wave,stage=stage,
            program=load_program(winner).sha256,runtime=canonical(runtime_check()),
            trace=canonical(trace),cases=canonical([r for r,_ in specs(stage)]))
    return trace


def verify_local_cache():
    """Optional cross-check against per-episode caches, without running any turns."""
    counts={"development":0,"program":0,"text":0,"text_calls":0,"text_repairs":0}
    for source in (HERE/"waves").glob("*/development.json"):
        for name,episodes in read(source).items():
            for episode in episodes:
                key=canonical(episode["pair"])[:18]+".json"
                assert read(RUN/"development"/name/key)==episode
                counts["development"]+=1
    for source in (HERE/"runs").glob("*/*/trajectories.json"):
        name,stage=source.parent.relative_to(HERE/"runs").parts
        for (_,t),episode in zip(specs(stage),read(source),strict=True):
            assert read(RUN/"games"/name/stage/filename(t))==episode
            counts["program"]+=1
    for source in (HERE/"text").glob("*/episodes.json"):
        stage=source.parent.name
        first=read(source.parent/"preflight.json")["openings"]
        _,charges=ledger(RUN/"text"/stage)
        for _,t in specs(stage):
            out=read(RUN/"text"/stage/"finished"/filename(t))
            assert out["valid"] and out["wave"]==stage and out["pair"]==t.pair_key
            assert out["episode"]==read(source)[t.pair_key]
            assert len(out["prompts"])==out["calls"] and out["prompts"][0]==first[t.pair_key]
            assert sum(c["ok"] for c in charges[t.record_key])>=out["calls"]
            counts["text"]+=1
            counts["text_calls"]+=out["calls"]
            counts["text_repairs"]+=out["repairs"]
    return counts


def costs(check_logs):
    entries=[]
    dirs=[("authors",f.parent.name,read(f)["usage"]) for f in sorted((HERE/"waves").glob("*/versions.json"))]
    dirs.extend(("text",f.parent.name,read(f)) for f in sorted((HERE/"text").glob("*/usage.json")))
    for kind,stage,u in dirs:
        if check_logs:
            assert ledger(RUN/kind/stage)[0]==u
        assert Decimal(u["usd"])<=Decimal(u["booked"])<=3 and not u["unsettled"]
        assert u["requests"]==u["successful"]+u["failures"]
        entries.append(dict(kind=kind,batch=stage,**u))
    total={k:sum(x[k] for x in entries) for k in ("requests","successful","failures","unpriced")}
    total.update({k:str(sum(Decimal(x[k]) for x in entries)) for k in ("usd","booked")})
    return dict(total=total,batches=entries)
