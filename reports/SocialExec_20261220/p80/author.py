"""Model authorship only. No candidate Python is imported or run on this host."""
from __future__ import annotations

import ast
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import re

from reports.SocialExec_20261220.p65.design import extract, files_prompt, rules
from reports.SocialExec_20261220.p66.core import ROOT, canonical, frozen, read, sha256_file, work
from reports.SocialExec_20261220.p67.meter import CAP, MAX_CALL, Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p69.design import MODEL, MAX_TOKENS, suite
from reports.SocialExec_20261220.p72.author import profile
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock
from socialrsi.workspace.initial import InitialWorkspace, starter, EDITABLE

HERE=Path(__file__).resolve().parent
RUN=ROOT/"runs/socialexec_p80"
SYSTEM="""You are the sole author of a reusable Python 3.12 workspace for a simultaneous game. Choose your
own strategy, assumptions, calculations and decision procedure. Optimize total score over unfamiliar games
and both roles. Some opponents exhibit clear regularities, others learn from you. Only the current visible
view and past observations are available. Never try to identify individuals, recover seeds, or special-case
instances or particular histories. Do not copy specific action sequences. Your action is executed directly.

Supply exactly four complete files. auto.py is fixed. It seeds random and persists a JSON memory for
this game only. Every turn has fresh Python globals. Do not rely on globals surviving a decision.
- strategy.py defines advise(c, moves, memory), returning (native move dict, small factual evidence dict).
  Include a concise explanation of your main signal or decision mode. No prints. Legal on the first
  and last turn. Use the same code in both roles. Think about the effect of your choices on later rounds.
- signals.py contains your reusable computation helpers used in strategy.py.
- checks.py runs standalone with python checks.py. Include meaningful deterministic assertions on synthetic
  examples, including legal moves for both roles. No prints needed. Avoid testing a specific random draw.
- GUIDE.md briefly explains your assumptions, reasoning, what might fail, and when you expect to benefit.

Only use your own strategy and signals modules and pure standard library computation. Allowed imports:
math, random, statistics, collections, itertools, functools, fractions, typing, operator, copy, json,
strategy, signals. No external libraries or pre-existing game modules. No I/O, introspection, environment,
source access, network, file operations, process control, clocks, dynamic execution or reseeding random.
Use only finite JSON-compatible values in the returned dicts and memory. Limit evidence to 600 JSON
characters. Keep memory below 32 KiB. A decision must finish within 2 seconds on one CPU.
Keep it compact enough to finish all four files. Return only source with no fences. Mark each file with a
line of the form @@FILE strategy.py followed by its contents. End the entire response with a line @@END."""

DIRECTIONS = (
    "Use your best general solution. Pay attention to learning from limited observations.",
    "Consider the problem of facing a strategic player who also reasons about your behavior. Decide for yourself how to address it.",
    "Consider how to collect useful information through interaction while controlling what the other player learns.",
    "Think about exploiting systematic behavior without being predictable. Derive a compact rule and check that it works from either role.",
    "Find a weakness of the previous model program, reason about its effects over a whole match and write your own improved version.",
    "Reconsider how the earlier program handles adaptive opponents. You may redesign instead of adding layers of prediction.",
    "Can the earlier program improve how quickly it discovers a regularity and how it handles inconsistent evidence? Design your own solution.",
    "Reassess the tradeoff between immediate payoff and long-term response to our choices. Improve the earlier program as you see fit.",
)
ALLOWED={"math","random","statistics","collections","itertools","functools","fractions","typing",
         "operator","copy","json","strategy","signals"}
BLOCK=("pair_key","::s","deck_seed","env_seed","other_roles","rhs_s0","rhs_s1","tom2","tom1",
       "pressure(","r18","reciprocity.py","offline_truth","request_id","api_key","ground_truth")


def entries():
    return {f"g{i:02}":dict(base="starter" if i<=4 else "rhs-r4",direction=goal)
            for i,goal in enumerate(DIRECTIONS,1)}


def prompt(info):
    if info["base"]=="starter":
        material=starter()
        label="Generic template. Specialize it independently."
    else:
        assert info["base"]=="rhs-r4"
        material=work("rhs-r4").export()["files"]
        label="Earlier model-written workspace. Replace all editable files with your own complete answer."
    body="\n".join((rules("rhs"),label,files_prompt(material),info["direction"]))
    if any(x in body.lower() for x in BLOCK) or len(body)>40000:
        raise RuntimeError("Unexpected author input")
    return [dict(role="user",content=body)]


def signature(messages):
    return canonical([MODEL,"low",MAX_TOKENS,SYSTEM,messages])


def validate(raw):
    # Provenance check only. Isolation is provided by the separate offline runner.
    files=extract(raw)
    assert files["auto.py"]==starter()["auto.py"]
    for name in EDITABLE:
        src=files[name]
        if any(x in src.lower() for x in BLOCK):
            raise ValueError("Unexpected source marker")
        if not name.endswith(".py"):
            continue
        for node in ast.walk(ast.parse(src,filename=name)):
            if isinstance(node,ast.Import) and any(a.name not in ALLOWED for a in node.names):
                raise ValueError("Unexpected import")
            if isinstance(node,ast.ImportFrom) and (node.module not in ALLOWED or node.level):
                raise ValueError("Unexpected import from")
            if isinstance(node,ast.Name) and node.id in {"open","eval","exec","compile","__import__","globals","locals"}:
                raise ValueError("Unexpected dynamic access")
            if isinstance(node,ast.Attribute) and (node.attr.startswith("__") or node.attr=="seed"):
                raise ValueError("Unexpected attribute")
    return InitialWorkspace.build("rhs",files)


def load_program(name):
    if not re.fullmatch(r"[a-z][0-9]{2,3}",name):
        raise ValueError(name)
    receipt=read(HERE/"authors"/name/"response.json")
    assert receipt["finish"]=="stop" and receipt["name"]==name
    assert receipt["stamp"]==read(HERE/"authors"/name/"request.json")["stamp"]
    rebuilt=validate(receipt["text"])
    exported=InitialWorkspace.read(HERE/"programs"/(name+".json"),"rhs")
    assert rebuilt==exported
    return rebuilt


def manifest(wave, jobs, messages):
    return dict(model=MODEL,effort="low",max_tokens=MAX_TOKENS,wave=wave,
                plan=sha256_file(HERE/"PLAN.md"),generator=sha256_file(HERE/"author.py"),
                parser=sha256_file(HERE.parent/"p65/design.py"),system=SYSTEM,jobs=jobs,
                inputs={k:signature(v) for k,v in messages.items()})


def generate(wave, jobs, live=False):
    assert __debug__ and MAX_TOKENS==32768 and CAP==3 and str(MAX_CALL)=="0.06"
    if (HERE/"qualified.json").exists() or (HERE/"stopped.json").exists():
        raise RuntimeError("No additional programs after qualification")
    messages={k:prompt(v) for k,v in jobs.items()}
    spec=manifest(wave,jobs,messages)
    folder=HERE/"waves"/wave
    raw=RUN/"authors"/wave
    if not live:
        frozen(folder/"plan.json",spec)
        print(wave,canonical(spec),len(jobs),"author prompts")
        return
    assert read(folder/"plan.json")==spec
    cfg=profile()
    with run_lock(raw):
        meter=Meter(raw)
        if meter.bad or meter.pending:
            raise RuntimeError("Billing requires reconciliation")

        def request(k):
            dest=HERE/"authors"/k
            out=dest/"response.json"
            stamp=spec["inputs"][k]
            frozen(dest/"request.json",dict(wave=wave,name=k,stamp=stamp,plan=canonical(spec)))
            if not out.exists():
                if (raw/".pause.request").exists():
                    raise RuntimeError("Paused")
                with (meter.scope(record_key=k,attempt=1,evaluated_model=MODEL),suite.ToolChat(cfg) as client):
                    try:
                        with decision_scope(1,1):
                            answer=client(MODEL,SYSTEM,messages[k],tools=None,reasoning_effort="low",
                                          max_tokens=MAX_TOKENS,_role="evaluated",tag=k)
                        frozen(out,dict(stamp=stamp,name=k,text=answer.get("text") or "",
                                        finish=answer.get("finish_reason")))
                    finally:
                        meter.abandon(ACTIVE_REQUEST.get())
            packet=read(out)
            assert packet["stamp"]==stamp
            result=dict(name=k,source=canonical(packet),workspace=None,error=None)
            try:
                if packet["finish"]!="stop":
                    raise ValueError("Incomplete response")
                ws=validate(packet["text"])
            except (ValueError,SyntaxError,TypeError) as exc:
                result["error"]=str(exc)[:200]
            else:
                frozen(HERE/"programs"/(k+".json"),ws.export())
                result["workspace"]=load_program(k).sha256
            print(k,result["error"] or result["workspace"][:12],flush=True)
            return result

        with ThreadPoolExecutor(max_workers=min(16,len(jobs))) as pool:
            pending={pool.submit(request,k):k for k in jobs}
            records={}
            errors=[]
            for future in as_completed(pending):
                k=pending[future]
                if future.exception():
                    errors.append((k,type(future.exception()).__name__))
                else:
                    records[k]=future.result()
        usage,charges=ledger(raw)
        print("author",len(records),"errors",errors,"billed",usage["usd"],"booked",usage["booked"],flush=True)
        if errors:
            raise RuntimeError("Resume incomplete author requests only")
        assert all(any(x["ok"] for x in charges[k]) for k in records)
        frozen(folder/"versions.json",dict(records=records,usage=usage))


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    generate("first",entries(),p.parse_args().live)
