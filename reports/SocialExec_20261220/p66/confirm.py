"""Check the earliest passing program via real scheduled receipts and native state transitions."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
import json

from reports.SocialExec_20261220.p65.runtime_check import reader
from reports.SocialExec_20261220.p65.evaluate import opening, advance
from reports.SocialExec_20261220.p65.verify import suite
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.workspace.paths import digest
from .assess import experiment, path_for, compact, group
from .core import (HERE,RUN,P65,ROOT,BASE,GAMES,BATCHES,work,read,frozen,sha256_file,canonical,
                   subset,table,save_snapshot)


def listed(game):
    for path in sorted((HERE/"prompts").glob("*.json")):
        for job in read(path)["tasks"]:
            if job["game"]!=game:
                continue
            key=job["record_key"]
            norm=HERE/"formats"/(key+"m.json")
            yield key+"m" if norm.exists() else key


def pick(game,spec):
    selected=None
    for key in listed(game):
        file=HERE/"candidates"/(key+".json")
        if not file.is_file():
            original=HERE/"receipts"/(key+".json")
            if original.is_file() and read(original)["issue"]:
                continue
            raise ValueError("Earlier candidate not evaluated: "+key)
        candidate=read(file)
        if candidate["passed"]:
            selected=candidate
            break
    if not selected:
        raise ValueError(f"No passing candidate for {game}")
    lock=selected["lock"]
    name=lock["name"]
    template=work(name)
    assert selected["checks"] and lock["experiment"]==canonical(spec)
    assert lock["sha256"]==template.sha256 and lock["game"]==game
    assert not read(HERE/"checks"/(name+".json"))["error"]
    for batch in BATCHES:
        planned=subset(game,batch)
        pairs=[r for r in selected["rows"] if r["batch"]==batch]
        assert [r["pair"] for r in pairs]==[c["pair"] for c in planned]
        assert group(pairs)==selected["scores"][batch] and selected["scores"][batch]["passed"]
        for case,row in zip(planned,pairs,strict=True):
            trial=read(path_for(name,case))
            assert compact(case,trial)==row and trial["lock"]==lock
    files=[HERE/"candidates"/(name+".json"), HERE/"snapshots"/(name+".json"),
           HERE/"confirm.py",P65/"runtime_check.py",BASE]
    files.extend(ROOT/"src/socialrsi"/k for k in ["agents/tool_loop.py","agents/social_tom/workspace_c.py",
        "agents/social_tom/__init__.py","workspace/shell_backend.py","workspace/unified.py"])
    hashes={p.relative_to(ROOT).as_posix():sha256_file(p) for p in files}
    package=dict(lock=lock,files=hashes,scores=selected["scores"],mode="offline_follow_scheduled",
                 external_calls=0,image=spec["image"])
    if game=="hanabi":
        package["hle_image"]=suite._docker_image_id("socialexec-hle:54e7959")
        assert package["hle_image"]
    return frozen(HERE/"selected"/(game+".json"),package)


def run(case,package):
    t=case["task"]
    seat=case["task"]["evaluated_seat"]
    name=package["lock"]["name"]
    template=work(name)
    assert package["lock"]["sha256"]==template.sha256
    path=HERE/"confirmations"/name/(canonical(case["pair"])[:16]+".json")
    expected=read(path_for(name,case))
    if path.exists():
        old=read(path)
        assert old["package"]==canonical(package) and old["pair"]==case["pair"] and old["score"]==expected["score"]
        assert [x["report"] for x in old["turns"]]==[x["report"] for x in expected["details"]]
        return old
    agent=build_social_tom_agent(method_id="SocialExec",benchmark=case["game"],episode_key="confirm",
        seat_name=seat,call_model=reader,model="offline-scripted",docker_image=package["image"],
        initial_workspace=template)
    initial=dict(agent.workspace.files)
    assert "memory.json" not in initial and not agent.workspace.audit
    steps=[]
    memory={}
    start=monotonic()
    with opening(t) as (engine,state):
        while not engine.is_terminal(state):
            assert engine.current_actor(state)==seat
            i=len(steps)
            ref=expected["details"][i]
            actual=json.loads(json.dumps(engine.seat_view(state,seat).extra_visible))
            assert actual==ref["visible"]
            result=agent.decide_turn(adapter=engine,state=state,seat_name=seat,turn_idx=i+1,tag_prefix="p66")
            assert not result.used_fallback and not result.repair_attempted and result.budget["model_calls"]==1
            assert result.audit["initial_workspace_sha256"]==template.sha256
            event,=result.audit["bash_audit"]
            assert event["scheduled_check"] and event["exit_code"]==0 and not event["preview_clipped"]
            report=json.loads(event["stdout"])
            assert report==ref["report"] and report["move"]==result.action.payload
            assert digest(agent.workspace._inputs["context.json"])==ref["view_sha256"]
            mem=json.loads(agent.workspace.files["memory.json"])
            assert mem["before"]==memory
            memory=mem["after"]
            advance(engine,state,result.action)
            row=dict(turn=i+1,view_sha256=ref["view_sha256"],report=report,memory_sha256=canonical(memory))
            if engine.name=="rhs":
                native=state.history[-1]
                row["outcome"]=dict(other=native["opp_choice"],payoff=native["eval_payoff"])
                assert row["outcome"]==ref["outcome"]
            if engine.name=="hanabi":
                row.update(lost_life=ref["lost_life"],critical_discard=ref["critical_discard"])
            steps.append(row)
        native=engine.score(state)
    assert all(agent.workspace.files[k]==v for k,v in initial.items())
    assert initial==template.checkout(case["game"])
    assert len(steps)==len(expected["details"]) and native["primary_score"]==expected["score"]
    assert native["termination_reason"]==expected["status"]
    result=dict(pair=case["pair"],program=name,package=canonical(package),game=case["game"],batch=case["batch"],
                sha256=template.sha256,score=native["primary_score"],text=case["text"],end=native["termination_reason"],
                elapsed_s=round(monotonic()-start,3),decisions=len(steps),turns=steps)
    frozen(path,result)
    print(name,t["item_id"],seat,t["repeat"],len(steps),result["score"],round(result["elapsed_s"],1),flush=True)
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("games",nargs="+",choices=GAMES)
    ap.add_argument("--workers",type=int,default=3)
    args=ap.parse_args()
    assert 1<=args.workers<=6
    spec=experiment()
    manifests={g:pick(g,spec) for g in args.games}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for game,manifest in manifests.items():
            jobs=[pool.submit(run,c,manifest) for b in BATCHES for c in subset(game,b)]
            results=[j.result() for j in jobs]
            print(game,len(results),"complete games,",sum(r["decisions"] for r in results),"confirmed decisions",flush=True)


if __name__=="__main__":
    main()
