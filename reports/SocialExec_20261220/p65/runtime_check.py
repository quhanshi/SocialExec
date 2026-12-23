"""Check several consecutive production decisions with an offline reader of the actual scheduled message."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from reports.SocialExec_20261220.p64.evaluate import advance,opening
from socialrsi.agents.social_tom import build_social_tom_agent

from .design import HERE, GAMES, read, save_snapshot, seed, sha256_file
from .schedule import tasks
from .verify import image_id


def reader(model,system,messages,**kw):
    """Return only the move the agent could actually read from its prompt."""
    payload = messages[-1]["content"].rsplit("Private scheduled data: ",1)[1]
    receipt,_ = json.JSONDecoder().raw_decode(payload)
    assert receipt["ok"] and receipt["tool"]=="bash" and receipt["command"]=="python auto.py"
    assert not receipt["truncated"]
    start=receipt["text"].index('{"move"')
    report,_=json.JSONDecoder().raw_decode(receipt["text"][start:])
    return {"text":json.dumps(report["move"])}


def run(t,manifest,expected):
    game,seat=t["benchmark"],t["evaluated_seat"]
    name,=(k for k,v in manifest["versions"].items() if k.startswith(game+"-") and v["arm"]=="feedback")
    template=seed(name)
    assert template.sha256==manifest["versions"][name]["sha256"]
    agent=build_social_tom_agent(method_id="SocialExec",benchmark=game,episode_key="runtime-"+game,
                                 seat_name=seat,call_model=reader,model="offline-scripted",
                                 docker_image=manifest["image"],initial_workspace=template)
    rows=[]
    with opening(t) as (engine,state):
        for i in range(min(3,len(expected["moves"]))):
            assert engine.current_actor(state)==seat
            out=agent.decide_turn(adapter=engine,state=state,seat_name=seat,turn_idx=i+1,tag_prefix="runtime")
            assert not out.used_fallback and not out.repair_attempted and out.budget["model_calls"]==1
            event,=out.audit["bash_audit"]
            assert event["scheduled_check"] and event["exit_code"]==0 and not event["preview_clipped"]
            report=json.loads(event["stdout"])
            assert report["evidence"]==expected["evidence"][i]
            assert out.action.payload==report["move"]==expected["moves"][i]
            memory=json.loads(agent.workspace.files["memory.json"])
            if i:
                assert memory["before"]==rows[-1]["after"]
            rows.append(dict(turn=i+1,report=report,after=memory["after"]))
            advance(engine,state,out.action)
    assert len(rows)>1 and "memory.json" not in template.checkout(game)
    print(game,len(rows),"consecutive production receipts agree",flush=True)
    return dict(game=game,name=name,sha256=template.sha256,pair=t["pair_key"],turns=rows)


def main():
    frozen=read(HERE/"sealed.json")
    assert image_id()==frozen["image"]
    inputs=tasks()["screen"]
    recorded=[json.loads(s) for s in (HERE/"actions.jsonl").read_text(encoding="utf-8").splitlines()]
    by_pair={r["pair"]:r for r in recorded if r["arm"]=="feedback"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(run,inputs[g][0],frozen,by_pair[inputs[g][0]["pair_key"]]) for g in GAMES]
        records=[j.result() for j in jobs]
    save_snapshot(HERE/"runtime_check.json",dict(model="offline-scripted",gateway_requests=0,
                  script=sha256_file(Path(__file__)),results=records))


if __name__=="__main__":
    main()
