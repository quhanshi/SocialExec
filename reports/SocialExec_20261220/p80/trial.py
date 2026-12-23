"""Select on development and A. Validate a single locked workspace on each new RHS panel."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from statistics import mean
from urllib.parse import urlparse

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import text
from reports.SocialExec_20261220.p79.report import check_episode
from reports.SocialExec_20261220.p79.trial import replay, rollout
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock

from .author import (HERE, RUN, CAP, MAX_CALL, MODEL, Meter, canonical, frozen, ledger,
                     read, sha256_file, suite)
from .develop import ranking, retry_infrastructure, verify_runtime
from .protocol import OLD, PRIOR, VALIDATION, next_validation, passed, seal, specs
from .provenance import load_program


def path_for(name, stage):
    return HERE/"runs"/name/stage


def candidate_order(wave):
    root=HERE/"waves"/wave
    st=read(root/"ranking.json")
    groups=read(root/"development.json")
    assert st["seal"]==canonical(read(HERE/"development.json"))
    assert st["runs"]==canonical(groups) and st["order"]==ranking(groups)
    for name in st["order"]:
        p=load_program(name)
        assert read(HERE/"authors"/name/"check.json")["passed"]
        assert read(root/"admissible.json")["candidates"][name]["workspace"]==p.sha256
    return st["order"]


def fresh_text(stage, candidate, tasks, live):
    # Keep text-only calls, receipts and model-workspace execution in separate locations.
    folder=HERE/"text"/stage
    raw=RUN/"text"/stage
    out=folder/"episodes.json"
    if out.exists():
        assert read(folder/"preflight.json")["candidate"]==canonical(candidate)
        return
    if not live:
        raise RuntimeError("New pure-text baseline requires --live")
    assert candidate==read(HERE/"gates"/stage/"candidate.json")
    assert not raw.is_relative_to(text.RUN) and raw.is_relative_to(RUN)
    assert stage not in OLD and CAP==3 and str(MAX_CALL)=="0.06"
    with ThreadPoolExecutor(2) as pool:
        openings=dict(pool.map(text.play,tasks))
    frozen(folder/"preflight.json",dict(candidate=canonical(candidate),openings=openings))
    _,profiles=suite.load_gateway_credentials_checked([t for _,t in tasks])
    profile,=profiles
    url=urlparse(profile.base_url)
    assert (url.scheme,url.hostname,profile.model)==("https","api.galaxywaveai.com",MODEL)
    with run_lock(raw):
        meter=Meter(raw)
        if meter.bad or meter.pending:
            raise RuntimeError("Unsettled charges")
        def play(spec):
            row,t=spec
            path=raw/"finished"/text.filename(t)
            if not path.exists():
                with meter.scope(record_key=t.record_key,attempt=1,evaluated_model=MODEL):
                    try:
                        frozen(path,text.play(spec,profile,openings))
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())
            result=read(path)
            assert result["valid"] and result["pair"]==t.pair_key and result["wave"]==row["wave"]==stage
            assert result["prompts"][0]==openings[t.pair_key] and len(result["prompts"])==result["calls"]
            print("text",stage,t.evaluated_seat,result["calls"],flush=True)
            return result
        # The P67 adapter uses one memo directory shared between this process's two workers.
        previous=text.TEXT
        try:
            text.TEXT=raw
            with ThreadPoolExecutor(2) as pool:
                results=list(pool.map(play,tasks))
        finally:
            text.TEXT=previous
        usage,charges=ledger(raw)
        assert not usage["unsettled"] and meter.spent<=CAP and not meter.bad
        for (_,t),r in zip(tasks,results,strict=True):
            assert sum(c["ok"] for c in charges[t.record_key])>=r["calls"]
        frozen(folder/"usage.json",usage)
        frozen(out,{r["pair"]:r["episode"] for r in results})
        print(stage,usage["requests"],"requests, booked USD",usage["booked"],flush=True)


def baseline(stage):
    folder=PRIOR/"rhs/text"/OLD[stage] if stage in OLD else HERE/"text"/stage
    episodes=read(folder/"episodes.json")
    assert set(episodes)=={t.pair_key for _,t in specs(stage)}
    return episodes


def summarize(name, stage, program, games, texts, *, native=False):
    rows=[]
    checks=[]
    for spec,game in zip(specs(stage),games,strict=True):
        _,t=spec
        base=texts[t.pair_key]
        assert game["arm"]=="program" and base["arm"]=="text"
        assert game["program"]==program and [x["move"] for x in game["reports"]]==game["moves"]
        for episode in (game,base):
            check_episode(episode,t,episode["arm"])
            checks.append((episode,spec))
        rows.append(dict(pair=t.pair_key,item=t.item_id,seat=t.evaluated_seat,other=t.other_roles,
                         seed=t.env_seed,repeat=t.repeat,opening=t.opening_sha256,
                         score=game["score"],text=base["score"],delta=game["score"]-base["score"]))
    if native:
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda pair: replay(*pair),checks))
    result=dict(name=name,stage=stage,program=program,rows=canonical(rows),games=canonical(games),
                baselines=canonical(texts),score=mean(r["score"] for r in rows),
                text=mean(r["text"] for r in rows),delta=mean(r["delta"] for r in rows),
                positive=passed(rows),reference_only=stage in ("oldB","oldC","C"))
    return rows,result


def evaluate(name,stage):
    program=load_program(name)
    texts=baseline(stage)
    folder=path_for(name,stage)
    path=folder/"trajectories.json"
    if path.exists():
        games=read(path)
    else:
        def evaluate_one(spec):
            file=RUN/"games"/name/stage/text.filename(spec[1])
            if not file.exists():
                frozen(file,retry_infrastructure(rollout,spec,program,None))
            return read(file)
        with ThreadPoolExecutor(2) as pool:
            games=list(pool.map(evaluate_one,specs(stage)))
    rows,result=summarize(name,stage,program.sha256,games,texts,native=not (folder/"result.json").exists())
    frozen(path,games)
    frozen(folder/"pairs.json",rows)
    frozen(folder/"result.json",result)
    save_table(folder/"pairs.csv",rows)
    print(name,stage,result["score"],"vs",result["text"],"delta",result["delta"],flush=True)
    return result


def screens(stage):
    return ("A",)+VALIDATION[:VALIDATION.index(stage)]


def select(order, stage, evaluate_stage):
    attempts=[]
    for name in order:
        for panel in screens(stage):
            result=evaluate_stage(name,panel)
            attempts.append(dict(name=name,stage=panel,result=canonical(result)))
            if not result["positive"]:
                break
        else:
            return name,attempts
    return None,attempts


def screen(wave, runtime, verify=False):
    stage=next_validation()
    if stage is None or (HERE/"qualified.json").exists():
        raise RuntimeError("Qualified already")
    gate=HERE/"gates"/stage
    # After a failed validation, do not submit the same workspace under another name.
    failed={read(HERE/"gates"/s/"candidate.json")["program"] for s in screens(stage)[1:]}
    order=[n for n in candidate_order(wave) if load_program(n).sha256 not in failed]
    def old_result(n,s):
        d=path_for(n,s)
        rows,answer=summarize(n,s,load_program(n).sha256,read(d/"trajectories.json"),baseline(s))
        assert read(d/"result.json")==answer and read(d/"pairs.json")==rows
        return answer
    name,attempts=select(order,stage,old_result if verify else evaluate)
    trace=frozen(gate/(wave+".json"),dict(ordered=order,attempts=attempts,winner=name))
    if not name:
        print("Exhausted",wave,stage,flush=True)
        return None
    candidate=dict(name=name,wave=wave,program=load_program(name).sha256,stage=stage,
                   runtime=canonical(runtime),trace=canonical(trace),
                   cases=canonical([r for r,_ in specs(stage)]))
    frozen(gate/"candidate.json",candidate)
    print("Locked",stage,name,candidate["program"][:16],flush=True)
    return candidate


def validate(runtime,live):
    stage=next_validation()
    if stage is None:
        raise RuntimeError("Qualified already")
    if (HERE/"qualified.json").exists():
        info=read(HERE/"qualified.json")
        assert stage==info["stage"] and info["runtime"]==canonical(runtime)
        result=evaluate(info["name"],stage)
        assert info["result"]==canonical(result) and result["positive"]
        frozen(HERE/"gates"/stage/"outcome.json",result)
        return
    gate=HERE/"gates"/stage
    info=read(gate/"candidate.json")
    assert screen(info["wave"],runtime,verify=True)==info
    fresh_text(stage,info,specs(stage),live)
    result=evaluate(info["name"],stage)
    assert result["program"]==info["program"]
    if result["positive"]:
        frozen(HERE/"qualified.json",dict(**info,result=canonical(result)))
    frozen(gate/"outcome.json",result)
    print("qualified",result["positive"],flush=True)


def reference(runtime,live):
    qualified=read(HERE/"qualified.json")
    stage,name=qualified["stage"],qualified["name"]
    version=load_program(name).sha256
    assert qualified["runtime"]==canonical(runtime) and version==qualified["program"]
    assert qualified["result"]==canonical(read(HERE/"gates"/stage/"outcome.json"))
    assert next_validation() is None
    for s in screens(stage)+(stage,):
        answer=evaluate(name,s)
        assert answer["positive"] and version==answer["program"]
        if s==stage:
            assert canonical(answer)==qualified["result"]
    old={s:canonical(evaluate(name,s)) for s in ("oldB","oldC")}
    candidate=frozen(HERE/"gates/C/candidate.json",dict(name=name,program=version,stage="C",
                     qualified=canonical(qualified),historical=old,cases=canonical([r for r,_ in specs("C")])))
    fresh_text("C",candidate,specs("C"),live)
    final=evaluate(name,"C")
    assert final["program"]==version
    frozen(HERE/"gates/C/outcome.json",final)
    frozen(HERE/"stopped.json",dict(name=name,program=version,qualified=canonical(qualified),
                                    reference=canonical(final)))
    print("C complete. Stopped.",flush=True)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("screen","validate","reference"))
    parser.add_argument("--wave",default="first")
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    with run_lock(RUN/"gates"):
        if (HERE/"stopped.json").exists():
            raise RuntimeError("Already stopped after C")
        runtime=frozen(HERE/"runtime.json",dict(protocol=canonical(seal()),dev=canonical(verify_runtime()),
                                               trial=sha256_file(HERE/"trial.py")))
        if args.mode=="screen":
            screen(args.wave,runtime)
        elif args.mode=="validate":
            validate(runtime,args.live)
        else:
            reference(runtime,args.live)


if __name__=="__main__":
    main()
