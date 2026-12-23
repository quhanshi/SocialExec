"""Local edits authored by the same model. Only literal, validated source changes are applied."""
from __future__ import annotations

import argparse
import ast
import asyncio
from dataclasses import asdict
from decimal import Decimal
from functools import partial
import json
import os
import re
from urllib.parse import urlparse

from .core import HERE,ROOT,RUN,read,digest,sha256_file,work,frozen,InitialWorkspace
from .generate import CAP, spent, DEFAULT_MODEL, Job, request, suite, AdaptivePoolScheduler, rules, load_max_output_tokens

SYSTEM="""You are the program author. Improve one previous model-generated game strategy via a focused small patch. Use only the public rule specification and own visible information from c and moves. No hardcoding particular episodes, inputs, player labels or seeds. No extra imports, I/O, network, external data, source loading, introspection or side effects. The host does literal string substitution. Keep the existing advise(c, moves, memory) contract, return one native legal move and concise JSON evidence. Retain all other behavior. No prose or Markdown. No full program. Be brief.

Output only a JSON object {"edits":[{"file":"strategy.py","find":"exact substring","replace":"replacement substring"}],"note":"brief English change for GUIDE.md"}. Each find must occur exactly once, counting whitespace. Use very short search strings. Use JSON escape sequences for newlines. The strategy.py file is editable. Only edit checks.py if explicitly requested; do not weaken or delete sound assertions. Use at most six edits. Keep note under 220 characters."""


def apply(parent,raw):
    clean=raw.strip().removeprefix(chr(96)*3+"json").removeprefix(chr(96)*3).removesuffix(chr(96)*3)
    data=json.loads(clean)
    source=parent.export()["files"]
    if not isinstance(data,dict) or not 1<=len(data.get("edits",[]))<=6:
        raise ValueError("Need 1-6 literal edits")
    for e in data["edits"]:
        file=e["file"]
        if file not in ("strategy.py","checks.py"):
            raise ValueError("Non-source edit")
        old,new=e["find"],e["replace"]
        if not isinstance(old,str) or not isinstance(new,str) or not old.strip() or source[file].count(old)!=1:
            raise ValueError("Edit must identify one exact span: "+str(old)[:160])
        source[file]=source[file].replace(old,new,1)
    for file in ("strategy.py","checks.py"):
        code=ast.parse(source[file],file)
        if file=="checks.py" and not any(isinstance(n,ast.Assert) for n in ast.walk(code)):
            raise ValueError("No assertions")
        if file=="strategy.py" and not any(isinstance(n,ast.FunctionDef) and n.name=="advise" for n in code.body):
            raise ValueError("No strategy")
    note=data.get("note","")
    if note:
        source["GUIDE.md"]=source["GUIDE.md"].rstrip()+"\n\n"+str(note).strip()+"\n"
    return InitialWorkspace.build(parent.benchmark,source),data


def preview(wave,path):
    jobs=[]
    for label,parent,direction in read(HERE/"directions"/(wave+".json"))["entries"]:
        base=work(parent)
        if not re.fullmatch(base.benchmark+"-[a-z0-9]+",label):
            raise ValueError("Invalid id")
        prompt=rules(base.benchmark)+"\nCurrent strategy.py\n"+base.export()["files"]["strategy.py"]
        if "checks.py" in direction:
            prompt+="\nCurrent checks.py\n"+base.export()["files"]["checks.py"]
        prompt+="\nRequested change from aggregate development diagnosis:\n"+direction
        if any(k in prompt.lower() for k in ("q_truth","b_truth","opponent_goal","deck_seed","env_seed","pair_key","ct_b0","r18script","::s")):
            raise ValueError("Input outside permitted scope")
        job=Job(label,base.benchmark,"model_edit",DEFAULT_MODEL,"low",load_max_output_tokens())
        assert not (HERE/"receipts"/(label+".json")).exists()
        jobs.append(dict(**asdict(job),parent=parent,parent_sha256=base.sha256,user=prompt))
    assert 0<len(jobs)==len({r["record_key"] for r in jobs})<=10
    frozen(path,dict(experiment_id="workspace/p66_edit",protocol_version="patch_v1",
                     generator=sha256_file(HERE/"revise.py"),plan=sha256_file(HERE/"PLAN.md"),
                     tasks=jobs,system=SYSTEM,ceiling_usd=str(CAP)))
    print("Preview",[(e["record_key"],len(e["user"])) for e in jobs])


def save(job,entry,wave,answer):
    name=job.record_key
    parent=work(entry["parent"])
    assert parent.sha256==entry["parent_sha256"]
    raw=answer["text"]
    row=dict(**asdict(job),wave=wave,parent=entry["parent"],parent_sha256=parent.sha256,
             prompt_sha256=digest(SYSTEM+"\n"+entry["user"]),raw_sha256=digest(raw),
             finish_reason=answer["finish_reason"],usage=answer["usage"])
    try:
        if answer["finish_reason"]!="stop":
            raise ValueError("Response ended "+str(answer["finish_reason"]))
        template,edits=apply(parent,raw)
    except (ValueError,KeyError,SyntaxError,TypeError) as exc:
        row.update(issue=str(exc)[:240],sha256=None)
    else:
        row.update(issue=None,sha256=template.sha256)
        frozen(HERE/"edits"/(name+".json"),edits)
        frozen(HERE/"snapshots"/(name+".json"),{**template.export(),"generation":row})
    frozen(HERE/"receipts"/(name+".json"),row)
    print(name,row["issue"] or row["sha256"],flush=True)
    return suite._with_request_cost({**row,"model_calls":1})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wave")
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    wave=args.wave
    if not wave.isalnum():
        raise ValueError("Invalid wave")
    os.environ["SOCIALEXEC_STREAM"]="0"
    preview_file=HERE/"prompts"/(wave+".json")
    if not args.live:
        return preview(wave,preview_file)
    plan=read(preview_file)
    assert plan["system"]==SYSTEM and plan["generator"]==sha256_file(HERE/"revise.py")
    assert plan["plan"]==sha256_file(HERE/"PLAN.md")
    jobs=[Job(**{k:e[k] for k in Job.__annotations__}) for e in plan["tasks"]]
    index={e["record_key"]:e for e in plan["tasks"]}
    folder=RUN/"model"/wave
    left=CAP-spent()
    if left<Decimal("0.10")*len(jobs) or (folder/"requests.jsonl").exists():
        raise ValueError("Repeated batch or insufficient allocation")
    for j in jobs:
        assert j.max_tokens==32768 and j.model=="deepseek-v4.1-flash-1214"
        assert not (HERE/"receipts"/(j.record_key+".json")).exists()
        assert not (HERE/"selected"/(j.game+".json")).exists()
    creds,profiles=suite.load_gateway_credentials_checked(jobs)
    profile,=profiles
    remote=urlparse(profile.base_url)
    if remote.scheme!="https" or remote.hostname!="api.galaxywaveai.com":
        raise ValueError("Destination outside authorized scope")

    def worker(job,scheduler):
        entry=index[job.record_key]
        result=asyncio.run(request(profile,job,SYSTEM,entry["user"]))
        frozen(folder/"responses"/(job.record_key+".json"),result)
        return save(job,entry,wave,result)

    r=suite.execute_batch(tasks=jobs,run_dir=folder,frozen=plan,prepare=lambda _:None,
        prices=suite.load_prices(ROOT),billing_provider=suite.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles)),
        worker=worker,secrets=(profile.api_key,),initial_concurrency=len(jobs),max_concurrency=len(jobs),
        docker_concurrency=1,show_progress=False,max_tokens=57000*len(jobs),max_balance_drop=str(min(left,Decimal("1.20"))),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(r["state"],r.get("error_count"),"total USD",spent())
    if r["state"]!="completed" or r.get("error_count"):
        raise SystemExit(1)


if __name__=="__main__":
    main()
