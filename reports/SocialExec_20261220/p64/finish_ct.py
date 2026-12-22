"""Last two length failures, one technical follow-up each. No score feedback."""
from __future__ import annotations

import argparse
import ast
import asyncio
from functools import partial
import os

from .generate import (RULES, SYSTEM, HERE, RUN, ROOT, Draft, digest, save_snapshot, source_from,
                       suite, sha256_file, AdaptivePoolScheduler)
from .recover import read, request


def job(t):
    failed = read(HERE/"programs"/(t.record_key+".json"))
    assert failed["finish_reason"] == "length"
    prefix = failed["source"].removeprefix("\x60\x60\x60python\n")
    if not prefix:
        mode = "regeneration"
        user = RULES["ct"] + ("\nYour last request consumed its whole 32768 token allowance before "
            "emitting any code. Write a compact complete working version now. Favor simple logic and "
            "finish in about 120 lines. Do not output anything but Python.")
    else:
        mode = "completion"
        prefix = prefix.rsplit("\n", 1)[0] + "\n"
        user = RULES["ct"] + ("\nThe original file was interrupted before decide was implemented. "
            "Complete it without changing existing functions. Return just the missing suffix as Python, "
            "starting on the next line at the appropriate indentation. Keep the suffix short. "
            "You must define decide(obs, memory). This is the already saved prefix:\n") + prefix
    return dict(record_key=t.record_key, model=t.model, max_tokens=t.max_tokens, reasoning_effort=t.reasoning_effort,
                parent=failed["sha256"], system=SYSTEM, user=user, prefix=prefix, mode=mode)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    root = RUN.parent/"followup2"
    tasks = [Draft("ct",i) for i in (2,3)]
    preview = HERE/"followup2.json"
    m = dict(experiment_id="workspace/p64", protocol_version="ct_length_v1",
             tasks=[job(t) for t in tasks], timeout=480, retries=0,
             hashes={f:sha256_file(HERE/f) for f in ("finish_ct.py","recover.py","generate.py")})
    if not args.live:
        save_snapshot(preview,m)
        print([(d["record_key"],d["mode"],len(d["prefix"])) for d in m["tasks"]])
        return
    assert read(preview) == m
    creds,profiles=suite.load_gateway_credentials_checked(tasks)
    profile,=profiles

    def worker(t, scheduler):
        key=t.record_key
        d=next(e for e in m["tasks"] if e["record_key"]==key)
        outfile=root/"responses"/(key+".json")
        target=HERE/"repairs"/(key+".json")
        if outfile.is_file():
            ans=read(outfile)
        else:
            if target.exists():
                raise ValueError("Refusing to replace an existing revision")
            ans=asyncio.run(request(profile,t,d["system"],d["user"]))
            save_snapshot(outfile,ans)
        raw=ans["text"]
        source=d["prefix"]+source_from(raw)
        try:
            tree=ast.parse(source)
            syntax="ok" if any(getattr(n,"name",None)=="decide" for n in tree.body) else "missing decide"
        except SyntaxError as exc:
            syntax=f"{exc.msg} at line {exc.lineno}"
        entry=dict(record_key=key,benchmark=t.benchmark,model=t.model,sample=t.sample,
                   reasoning_effort=t.reasoning_effort,max_tokens=t.max_tokens,sha256=digest(source),
                   syntax=syntax,raw_sha256=digest(raw),model_calls=1,finish_reason=ans["finish_reason"],
                   usage=ans["usage"],prompt_sha256=digest(d["system"]+"\n"+d["user"]),
                   parent=d["parent"],batch="followup2",mode=d["mode"])
        save_snapshot(target,dict(format="socialrsi.frozen.v1", **entry, source=source))
        print(key,syntax,entry["finish_reason"],entry["sha256"][:12],flush=True)
        return suite._with_request_cost(entry)

    result=suite.execute_batch(tasks=tasks,run_dir=root,frozen=m,worker=worker,prepare=lambda _:None,
        prices=suite.load_prices(ROOT),billing_provider=suite.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles)),
        secrets=(profile.api_key,),initial_concurrency=2,max_concurrency=2,
        show_progress=False,max_tokens=90000,max_balance_drop="1.0",
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(result["state"],result.get("stop_reason"),result.get("usage"))
    if result["state"]!="completed":
        raise SystemExit(1)


if __name__=="__main__":
    main()
