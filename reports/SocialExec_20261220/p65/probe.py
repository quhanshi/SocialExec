"""Offline preview of six SocialExec first decisions. Scripted replies only."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from reports.SocialExec_20261220.p62.verify import opening
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.runtime.accounting import decision_scope

from .design import (DEFAULT_MODEL, GAMES, HERE, Job, ROOT, digest,
                     load_max_output_tokens, read, save_snapshot, seed, sha256_file)
from .schedule import tasks
from .verify import image_id


def decide(job, condition, template, image, chat, semaphore=None):
    seat = condition["evaluated_seat"]
    calls = []

    def ask(model, system, messages, **kw):
        assert model==job.model and kw["reasoning_effort"]==job.reasoning_effort
        prompt = system+json.dumps(messages,ensure_ascii=False)
        assert not any(term in prompt for term in ("q_truth","b_truth","env_seed","deck_seed",condition["pair_key"]))
        if template and not calls:
            assert "A task workspace is preloaded" in prompt
        result = chat(model, system, messages, **kw)
        calls.append(dict(prompt_sha256=digest(prompt), max_tokens=kw["max_tokens"],
                          finish=result.get("finish_reason"), tools=len(result.get("tool_calls") or []),
                          usage=result.get("usage",{})))
        return result

    with opening(condition) as (engine,state):
        assert engine.current_actor(state)==seat
        view = engine.seat_view(state,seat)
        key = digest(json.dumps(view.extra_visible,sort_keys=True))
        agent = build_social_tom_agent(method_id="SocialExec",benchmark=job.game,
            episode_key=job.record_key,seat_name=seat,call_model=ask,model=job.model,
            reasoning_effort=job.reasoning_effort,docker_image=image,semaphore=semaphore,
            initial_workspace=template)
        ws = agent.workspace
        before = dict(ws.files)
        with decision_scope(1,view.round_no):
            decision = agent.decide_turn(adapter=engine,state=state,seat_name=seat,
                                         turn_idx=1,tag_prefix="p65_probe")
        events = decision.audit["bash_audit"]
        scheduled = [r for r in events if r.get("scheduled_check")]
        assert len(scheduled)==int(bool(template))
        assert decision.audit.get("initial_workspace_sha256")== (template.sha256 if template else None)
        advice = json.loads(scheduled[0]["stdout"]) if scheduled else None
        move = decision.action.payload if decision.action else None
        valid = move is not None and not decision.used_fallback
        if valid:
            engine.execute_action(state,decision.action)
        changed = sorted(k for k in set(ws.files) | set(before)
                         if k!="memory.json" and ws.files.get(k)!=before.get(k))
        submitted = [r for r in events if not r.get("scheduled_check")]
        if template:
            assert template.checkout(job.game)==before
        return dict(**asdict(job),pair=condition["pair_key"],seat=seat,view_sha256=key,
                    initial_workspace_sha256=ws.initial_workspace_sha256,model_calls=len(calls),calls=calls,
                    valid=valid,move=move,repaired=decision.repair_attempted,fallback=decision.used_fallback,
                    scheduled=len(scheduled),advice=advice,
                    agrees=(move==advice["move"]) if advice and valid else None,
                    memory_present="memory.json" in ws.files,changed=changed,
                    manual_shell=len(submitted),manual_errors=sum(bool(r["exit_code"]) for r in submitted),
                    manual_writes=manual_writes(submitted))


def manual_writes(events):
    """A change maps path to digest. A deletion is just a path."""
    return sorted({p for row in events for p in (*row["changed"], *row["deleted"])})


def prepare_probes():
    frozen=read(HERE/"sealed.json")
    assert all(sha256_file(ROOT/name)==v for name,v in frozen["inputs"].items())
    image=image_id()
    assert frozen["image"]==image
    versions=frozen["versions"]
    conditions={g:rows[0] for g,rows in tasks()["screen"].items()}
    names={n.split("-")[0]:n for n,record in versions.items() if record["arm"]=="feedback"}
    templates={g:seed(names[g]) for g in GAMES}
    assert all(t.sha256==versions[names[g]]["sha256"] for g,t in templates.items())
    jobs=[Job(g+"-"+a,g,a,DEFAULT_MODEL,"low",load_max_output_tokens())
          for g in GAMES for a in ("empty","preloaded")]
    spec=dict(experiment_id="workspace/p65_probe",protocol_version="single_decision_v1",
              jobs=[asdict(j) for j in jobs], source=sha256_file(Path(__file__)),
              conditions=conditions,seal=sha256_file(HERE/"sealed.json"),image=image)
    return spec,jobs,conditions,templates,image


def main():
    spec,jobs,conditions,templates,image=prepare_probes()
    path=HERE/"probe_plan.json"
    starts={}
    for j in jobs:
        def chat(model, system, messages, **kwargs):
            first=conditions[j.game]
            if j.game=="hanabi":
                with opening(first) as (engine,state):
                    view=engine.seat_view(state,first["evaluated_seat"]).extra_visible
                    move=view["legal_moves"][0]
            else:
                move={"action":"withdraw" if j.game=="ct" else 0}
            return {"text":json.dumps(move)}
        record=decide(j,conditions[j.game],templates[j.game] if j.arm=="preloaded" else None,image,chat)
        assert record["valid"] and record["model_calls"]==1 and not record["repaired"]
        print(j.record_key,record["valid"],record["scheduled"],record["advice"],flush=True)
        starts[j.record_key]=dict(view=record["view_sha256"],prompt=record["calls"][0]["prompt_sha256"])
    spec["starts"]=starts
    if path.exists() and read(path)!=spec:
        # Preserve the original preflight. Only bookkeeping may change on recovery.
        old=read(path)
        if {**old, "source":spec["source"]}!=spec:
            raise ValueError("Probe preview mismatch")
        path=HERE/"probe_retry_plan.json"
        if path.exists() and read(path)!=spec:
            raise ValueError("Retry preview mismatch")
    save_snapshot(path,spec)


if __name__=="__main__":
    main()
