"""Generate a single extension. The author receives no trial records or opponent labels."""
from argparse import ArgumentParser
from pathlib import Path

from reports.SocialExec_20261220.p65.design import files_prompt, rules
from reports.SocialExec_20261220.p67.meter import Meter
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p72.author import SYSTEM, extract, profile
from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.runtime.accounting import ACTIVE_REQUEST, decision_scope
from socialrsi.runtime.storage import run_lock

from .panels import (GAMES, HERE, RUN, canonical, frozen, read, sha256_file, pilot, template)


def prompt(game,version):
    initial=template(game,"v0")
    files={k:v for k,v in initial.export()["files"].items() if k in ("signals.py","strategy.py","GUIDE.md")}
    direction=(HERE/game/"directions"/(version+".txt")).read_text(encoding="utf-8")
    combined="\n".join((rules(game),files_prompt(files),direction))
    if len(combined)>55000 or any(x in combined.lower() for x in (
        "q_truth","b_truth","deck_seed","env_seed","pair_key","true_hands","offline_truth",
        "other_roles","::s","rhs_s0","ct_b0","hanabi_d","r18","tom2","tom1","tom0")):
        raise ValueError("Unexpected prompt fields")
    return [dict(role="user",content=combined)]


def author(game,version,live):
    assert version.isascii() and version.isalnum() and version!="v0"
    folder=HERE/game
    if (folder/"stopped.json").exists() or any(
            read(p)["positive"] and read(p)["fresh"] for p in folder.glob("*/B*/result.json")):
        raise RuntimeError("Already qualified")
    messages=prompt(game,version)
    model=pilot.MODEL
    assert pilot.MAX_TOKENS==32768 and pilot.CAP==3
    stamp=canonical([model,"low",pilot.MAX_TOKENS,SYSTEM,messages])
    if not live:
        print(stamp)
        return
    base=template(game,"v0")
    raw=RUN/game/"author"/version
    archive=folder/"author"/version
    with run_lock(raw):
        meter=Meter(raw)
        assert not meter.pending and not meter.bad
        frozen(archive/"input.json",dict(stamp=stamp,parent=base.sha256,model=model,effort="low",
                max_tokens=pilot.MAX_TOKENS,source=sha256_file(Path(__file__)),plan=sha256_file(HERE/"PLAN.md")))
        memo=raw/"reply.json"
        if not memo.exists():
            with (meter.scope(record_key=game+"_"+version,attempt=1,evaluated_model=model),
                    pilot.suite.ToolChat(profile()) as client):
                try:
                    with decision_scope(1,1):
                        msg=client(model,SYSTEM,messages,tools=None,reasoning_effort="low",
                                   max_tokens=pilot.MAX_TOKENS,_role="evaluated",tag=version)
                    frozen(memo,dict(stamp=stamp,text=msg.get("text") or "",finish=msg.get("finish_reason")))
                finally:
                    meter.abandon(ACTIVE_REQUEST.get())
        answer=read(memo)
        usage,_=ledger(raw)
        frozen(archive/"usage.json",usage)
        assert answer["stamp"]==stamp and answer["finish"]!="length"
        code=extract(answer["text"])
        function=archive/"compare.txt"
        if not function.exists():
            function.write_bytes(code.encode())
        assert function.read_bytes()==code.encode()
        program=attach_comparison(base,code)
        frozen(folder/"programs"/(version+".json"),program.export())
        frozen(folder/"programs"/(version+"_origin.json"),dict(study="P79",input=stamp,
                 file=sha256_file(function),workspace=program.sha256))
        print(game,version,program.sha256,len(code.splitlines()),usage["booked"],flush=True)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("game",choices=GAMES)
    p.add_argument("version")
    p.add_argument("--live",action="store_true")
    author(**vars(p.parse_args()))
