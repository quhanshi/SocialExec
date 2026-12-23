"""One task / one version / one batch. Only --live may run a new text baseline."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import urlparse

from reports.SocialExec_20261220.p65.evaluate import Runner
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import text, world
from reports.SocialExec_20261220.p67.meter import Meter, CAP, MAX_CALL
from reports.SocialExec_20261220.p69.analyze import ledger
from socialrsi.runtime.accounting import ACTIVE_REQUEST
from socialrsi.runtime.storage import run_lock

from .panels import (HERE, RUN, ROOT, IMAGES, GAMES, canonical, frozen, read, sha256_file,
                     groups, portion, template, pilot, summary)


def result(game, version, stage):
    return HERE/game/version/stage


def earlier(game, stage):
    return sorted((HERE/game).glob("*/"+stage+"/result.json"))


def authorize(game, version, stage, sha):
    chain = [s for s in groups(game) if s.startswith("B")]
    if (HERE/game/"stopped.json").exists():
        raise RuntimeError("Already stopped after C")
    for s in chain:
        for p in earlier(game, s):
            prior=read(p)
            if prior["positive"] and prior["fresh"] and (stage!="C" or prior["version"]!=version):
                raise RuntimeError("This task qualified. Only C with that exact version remains.")
    if stage=="A":
        return
    def passed(s):
        p = result(game, version, s)/"result.json"
        if not p.exists():
            return False
        x = read(p)
        assert (x["game"],x["stage"],x["version"],x["program"])==(game,s,version,sha)
        assert x["rows"] == canonical(read(p.parent/"pairs.json"))
        return x["positive"]
    if not passed("A"):
        raise RuntimeError("Require a strictly positive complete A for this version")
    if stage=="C":
        for s in chain:
            if not passed(s):
                break
            entered=read(HERE/game/"text"/s/"entered.json")
            if entered["program"]==sha and entered["version"]==version:
                return
        raise RuntimeError("Need a positive fresh B with the identical frozen program")
    for s in chain[:chain.index(stage)]:
        if not passed(s):
            raise RuntimeError("Recheck all previously unsuccessful batches as development first")
        if read(HERE/game/"text"/s/"entered.json")["program"] == sha:
            raise RuntimeError("Already passed a fresh B. Go to C.")


def check_policy():
    lock = read(HERE/"design.json")
    assert __debug__ and lock["plan"]==sha256_file(HERE/"PLAN.md")
    assert lock["code"]==sha256_file(HERE/"panels.py")
    assert lock["protocol"]==text.policy_hashes() and lock["images"]==IMAGES
    assert image_id()==IMAGES["guest"] and CAP==3 and str(MAX_CALL)=="0.06"
    assert pilot.suite._docker_image_id("socialexec-hle:54e7959")==IMAGES["environment"]
    extra = [HERE/"trial.py", HERE.parent/"p65"/"evaluate.py", HERE.parent/"p65"/"verify.py"]
    extra.extend((ROOT/"src/socialrsi/workspace").rglob("*.py"))
    return frozen(HERE/"protocol.json",dict(design=canonical(lock),code={
        f.relative_to(ROOT).as_posix():sha256_file(f) for f in sorted(extra)}))


def replay(row, spec):
    t = spec[0]["task"]
    verify = world.replay(t,row["arm"],row["moves"],row["score"],row["end"])
    assert all(row[k]==v for k,v in verify.items()), (row["pair"],row["arm"])
    return verify


def live_text(tasks, folder, raw, seal):
    # P67's text adapter has one module-level memo location. Bind it only in this
    # single-batch process, for all worker threads together. Never touch P67 logs.
    assert not raw.is_relative_to(text.RUN) and raw.is_relative_to(RUN)
    _, profiles = pilot.suite.load_gateway_credentials_checked([t for _,t in tasks])
    profile, = profiles
    url = urlparse(profile.base_url)
    assert url.scheme=="https" and url.hostname=="api.galaxywaveai.com" and profile.model==pilot.MODEL
    with run_lock(raw):
        meter=Meter(raw)
        if meter.bad or meter.pending:
            raise RuntimeError("Incomplete billing record")
        original = text.TEXT
        text.TEXT = raw
        def worker(spec):
            row, t = spec
            out = raw/"finished"/text.filename(t)
            if not out.exists():
                with meter.scope(record_key=t.record_key,attempt=1,evaluated_model=pilot.MODEL):
                    try:
                        saved = text.play(spec,profile,seal["openings"])
                        frozen(out,saved)
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())
            saved=read(out)
            assert saved["wave"]==row["wave"] and saved["pair"]==t.pair_key and saved["valid"]
            assert (saved["prompts"] or [None])[0]==seal["openings"][t.pair_key]
            assert saved["calls"]==len(saved["prompts"])
            print("text",t.item_id,t.evaluated_seat,saved["calls"],"requests",flush=True)
            return saved
        try:
            with ThreadPoolExecutor(max_workers=16) as pool:
                records=list(pool.map(worker,tasks))
        finally:
            text.TEXT=original
        usage, charges=ledger(raw)
        assert usage["unsettled"]==0 and meter.spent<=CAP and not meter.bad
        for (_,t),r in zip(tasks,records,strict=True):
            assert sum(c["ok"] for c in charges[t.record_key])>=r["calls"]
        frozen(folder/"usage.json",usage)
        frozen(folder/"episodes.json",{r["pair"]:r["episode"] for r in records})
        print("batch",usage["requests"],"booked",usage["booked"],flush=True)


def text_rows(game, version, stage, sha, tasks, protocol, live):
    folder=HERE/game/"text"/stage
    raw=RUN/game/"text"/stage
    path=folder/"episodes.json"
    if stage=="A":
        refs=pilot.references(pilot.panel())
        data={t.pair_key:refs[t.pair_key,"text"] for _,t in tasks}
        frozen(path,data)
    else:
        if not path.exists() and not live:
            raise RuntimeError("New text calls require --live")
        entry=folder/"entered.json"
        if not entry.exists():
            frozen(entry,dict(game=game,stage=stage,program=sha,version=version,
                              protocol=canonical(protocol),tasks=canonical([r for r,_ in tasks])))
        entered=read(entry)
        assert entered["tasks"]==canonical([r for r,_ in tasks]) and entered["protocol"]==canonical(protocol)
        if not path.exists():
            assert (entered["version"],entered["program"])==(version,sha)
            with ThreadPoolExecutor(max_workers=3) as pool:
                openings=dict(pool.map(text.play,tasks))
            seal=frozen(folder/"preflight.json",dict(entered=canonical(entered),openings=openings))
            live_text(tasks,folder,raw,seal)
    data=read(path)
    assert set(data)=={t.pair_key for _,t in tasks}
    with ThreadPoolExecutor(max_workers=3) as pool:
        verified=list(pool.map(lambda spec:replay(data[spec[1].pair_key],spec),tasks))
    assert all(r["arm"]=="text" for r in verified)
    return {r["pair"]:r for r in verified}


def rollout(spec, program, base):
    row,t=spec
    task, seat=row["task"],t.evaluated_seat
    image=IMAGES["guest"]
    ws=workspace(task,program,image)
    assert "memory.json" not in ws.files
    moves, effects, reports=[],[],[]
    with world.opening(task) as (engine,state), closing(Runner(ws,image)) as guest:
        while not engine.is_terminal(state):
            view=start(ws,engine,state,len(moves)+1)
            raw,_=guest.step(ws)
            action,report=parse(engine,state,seat,view,raw)
            assert action.payload==report["move"]
            effects.append(world.advance(engine,state,seat,action.payload))
            moves.append(action.payload)
            reports.append(report)
        score,end=world.outcome(engine,state)
    data=world.record(task,"program",moves,effects,score,end)
    if base is not None:
        assert data["moves"]==base["moves"] and (score,end)==(base["score"],base["end"])
    return dict(**data,program=program.sha256,reports=reports)


def study(game,version,stage,live=False,workers=2):
    if not __debug__:
        raise RuntimeError("Requires assertions")
    program=template(game,version)
    tasks=portion(game,stage)
    folder=result(game,version,stage)
    protocol=check_policy()
    with run_lock(RUN/game/"guard"):
        authorize(game,version,stage,program.sha256)
        frozen(folder/"version.json",dict(program=program.sha256,protocol=canonical(protocol),
                                         cases=canonical([r for r,_ in tasks])))
        baselines=text_rows(game,version,stage,program.sha256,tasks,protocol,live)
        first=pilot.references(pilot.panel()) if version=="v0" and stage=="A" else {}
        def run_one(spec):
            _,t=spec
            cache=RUN/game/version/stage/text.filename(t)
            if not cache.exists():
                frozen(cache,rollout(spec,program,first.get((t.pair_key,"p66"))))
            row=read(cache)
            assert row["program"]==program.sha256 and len(row["reports"])==len(row["moves"])
            assert [r["move"] for r in row["reports"]]==row["moves"]
            replay(row,spec)
            return row
        with ThreadPoolExecutor(max_workers=workers) as pool:
            games=list(pool.map(run_one,tasks))
        paired=[]
        for (_,t),r in zip(tasks,games,strict=True):
            old=baselines[t.pair_key]
            assert old["opening"]==r["opening"]==t.opening_sha256
            paired.append(dict(pair=t.pair_key,item=t.item_id,seat=t.evaluated_seat,other=t.other_roles,
                               seed=t.env_seed,opening=t.opening_sha256,score=r["score"],text=old["score"],
                               delta=r["score"]-old["score"],steps=len(r["moves"]),end=r["end"],valid=True))
        fresh=stage!="A" and read(HERE/game/"text"/stage/"entered.json")["program"]==program.sha256
        answer=summary(game,version,stage,program.sha256,paired)
        answer["fresh"]=fresh
        frozen(folder/"pairs.json",paired)
        save_table(folder/"pairs.csv",paired)
        frozen(folder/"trajectories.json",games)
        frozen(folder/"result.json",answer)
        if stage=="C":
            assert fresh
            frozen(HERE/game/"stopped.json",dict(version=version,program=program.sha256,
                                                reference=canonical(answer)))
        print(game,version,stage,answer,flush=True)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("game",choices=GAMES)
    p.add_argument("version")
    p.add_argument("stage",choices=("A","B","C","B2","B3"))
    p.add_argument("--live",action="store_true")
    p.add_argument("--workers",type=int,choices=(1,2,3), default=2)
    args=p.parse_args()
    study(**vars(args))
