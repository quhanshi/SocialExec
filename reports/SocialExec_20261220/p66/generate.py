"""Explicitly scoped gateway requests for model-authored workspace revisions."""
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

from reports.SocialExec_20261220.p65.design import (
    DEFAULT_MODEL, Job, AdaptivePoolScheduler, files_prompt, load_max_output_tokens, request, rules, suite)
from .core import HERE, ROOT, RUN, InitialWorkspace, digest, frozen, read, save_snapshot, sha256_file, work
from .ideas import COMMON, FIRST

CAP=Decimal("3")
SYSTEM="""Improve a generic private SocialExec workspace specialized to a game. You are the author of the program. Reuse working parts. Only information supplied in c and moves can be observed. No opponent identities, episode lookup, memorized deals, seed guesses or special casing particular inputs. Maximize native game score over new games. One strategy must work for both seats. Use plain Python 3.12 and the existing modules. No I/O, network, external input, introspection, eval, source loading, processes or time. Fresh Python per move, only memory persists across calls in a game. memory starts as {}. You may mutate it using short JSON data. The fixed auto.py handles initial state and repeat execution. If needed the random module is already seeded. CPU limit three seconds per decision. Keep calculations efficient.

Write strategy.py implementing advise(c, moves, memory). Return a pair (one native legal move dict, concise evidence dict under 300 JSON characters). No printing. You can rely on the provided signals.py. Write meaningful synthetic tests in checks.py using assertions. They must pass as python checks.py without live game inputs. Keep response short, around 90-180 lines, don't rewrite existing helpers if you can reuse them. Keep your internal deliberation brief to avoid truncation.

Return ONLY these sections. The line @@FILE and the name must start each file. Omit signals.py entirely to inherit the original, or include the full module if it must change. Do not wrap in Markdown.
@@FILE strategy.py
...complete strategy...
@@FILE checks.py
...independent synthetic tests...
@@FILE GUIDE.md
...explain your approach, assumptions and risks in under 90 words...
@@END"""


def parse(raw,parent):
    raw=raw.strip().removeprefix(chr(96)*3+"python").removeprefix(chr(96)*3+"text").strip()
    raw=raw.removeprefix(chr(96)*3).removesuffix(chr(96)*3).strip()
    if not raw.endswith("@@END"):
        raise ValueError("Missing @@END")
    parts=re.split(r"(?m)^@@FILE[ \t]+([^\s]+)[ \t]*\r?\n",raw[:-5])
    names=parts[1::2]
    required={"strategy.py","checks.py","GUIDE.md"}
    if parts[0].strip() or len(set(names))!=len(names) or set(names) not in (required,required|{"signals.py"}):
        raise ValueError("Expected complete strategy, checks, GUIDE and optional signals")
    files=parent.export()["files"]
    for name,body in zip(names,parts[2::2],strict=True):
        files[name]=body.strip("\r\n")+"\n"
        if name.endswith(".py"):
            tree=ast.parse(files[name],name)
            if name=="strategy.py" and not any(isinstance(v,ast.FunctionDef) and v.name=="advise" for v in tree.body):
                raise ValueError("Missing advise")
            if name=="checks.py" and not any(isinstance(v,ast.Assert) for v in ast.walk(tree)):
                raise ValueError("Missing synthetic assertions")
    return InitialWorkspace.build(parent.benchmark,files)


def build(name,parent,direction):
    game=name.split("-")[0]
    template=work(parent)
    if not re.fullmatch("(rhs|hanabi|ct)-[a-z0-9]+",name) or game!=template.benchmark:
        raise ValueError("Wrong parent")
    job=Job(name,game,"model_revision",DEFAULT_MODEL,"low",load_max_output_tokens())
    assert job.model=="deepseek-v4.1-flash-1214" and job.max_tokens==32768
    user=rules(game)+"\nPrevious model workspace (auto.py is fixed):\n"+files_prompt(template.export()["files"])
    user+="\nDevelopment diagnosis, not a test case:\n"+COMMON[game]+"\nResearch direction:\n"+direction
    if any(k in user.lower() for k in ("q_truth","b_truth","opponent_goal","deck_seed","env_seed","pair_key","ct_b0","r18script","::s")):
        raise ValueError("Only use authorized workspace and development information")
    return dict(**asdict(job),parent=parent,parent_sha256=template.sha256,user=user)


def spent():
    total=Decimal(0)
    for p in (RUN/"model").glob("*/requests.jsonl"):
        for l in p.read_text(encoding="utf-8").splitlines():
            r=json.loads(l)
            if r.get("cost_usd") is None:
                if r.get("ok") or r.get("usage"):
                    raise ValueError("Unknown charge")
                continue
            total+=Decimal(str(r["cost_usd"]))
    return total


def store_response(job,entry,wave,answer):
    name=job.record_key
    text=answer["text"]
    parent=work(entry["parent"])
    assert parent.sha256==entry["parent_sha256"]
    row=dict(**asdict(job),wave=wave,parent=entry["parent"],parent_sha256=parent.sha256,
             prompt_sha256=digest(SYSTEM+"\n"+entry["user"]),raw_sha256=digest(text),
             finish_reason=answer["finish_reason"],usage=answer["usage"])
    try:
        if answer["finish_reason"]!="stop":
            raise ValueError("Response ended "+str(answer["finish_reason"]))
        template=parse(text,parent)
    except (ValueError,SyntaxError) as e:
        row.update(sha256=None,issue=str(e)[:320])
    else:
        row.update(sha256=template.sha256,issue=None)
        frozen(HERE/"snapshots"/(name+".json"),{**template.export(), "generation":row})
    frozen(HERE/"receipts"/(name+".json"),row)
    print(name,row["sha256"] or row["issue"],answer["usage"]["output_tokens"],flush=True)
    return suite._with_request_cost({**row,"model_calls":1})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("wave")
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    if not args.wave.isalnum():
        raise ValueError("Invalid batch")
    os.environ["SOCIALEXEC_STREAM"]="0"
    path=HERE/"prompts"/(args.wave+".json")
    if not args.live:
        rows=FIRST if args.wave=="g01" else read(HERE/"directions"/(args.wave+".json"))["entries"]
        entries=[build(*r) for r in rows]
        names={e["record_key"] for e in entries}
        if not 0<len(names)==len(entries)<=12 or any((HERE/"receipts"/(n+".json")).exists() for n in names):
            raise ValueError("Invalid names or repeated candidates")
        manifest=dict(experiment_id="workspace/p66",protocol_version="p66_v1",system=SYSTEM,
                      generator=sha256_file(HERE/"generate.py"),plan=sha256_file(HERE/"PLAN.md"),
                      tasks=entries,ceiling_usd=str(CAP))
        frozen(path,manifest)
        print("Preview",[(e["record_key"],len(e["user"])) for e in entries])
        return
    manifest=read(path)
    if (manifest["generator"]!=sha256_file(HERE/"generate.py") or manifest["system"]!=SYSTEM
            or manifest["plan"]!=sha256_file(HERE/"PLAN.md")):
        raise ValueError("Changed preview")
    jobs=[Job(**{k:e[k] for k in Job.__annotations__}) for e in manifest["tasks"]]
    index={e["record_key"]:e for e in manifest["tasks"]}
    left=CAP-spent()
    if left < Decimal("0.10")*len(jobs):
        raise ValueError("Insufficient remaining allocation for this wave")
    folder=RUN/"model"/args.wave
    if (folder/"requests.jsonl").exists():
        raise ValueError("No repeated paid batch")
    for job in jobs:
        j=index[job.record_key]
        assert work(j["parent"]).sha256==j["parent_sha256"]
        assert not (HERE/"receipts"/(job.record_key+".json")).exists()
        assert job.model==DEFAULT_MODEL and job.max_tokens==32768
    creds,profiles=suite.load_gateway_credentials_checked(jobs)
    profile,=profiles
    remote=urlparse(profile.base_url)
    if remote.scheme!="https" or remote.hostname!="api.galaxywaveai.com":
        raise ValueError("Destination outside authorized scope")

    def worker(job,scheduler):
        entry=index[job.record_key]
        answer=asyncio.run(request(profile,job,SYSTEM,entry["user"]))
        frozen(folder/"responses"/(job.record_key+".json"),answer)
        return store_response(job,entry,args.wave,answer)

    result=suite.execute_batch(tasks=jobs,run_dir=folder,frozen=manifest,prepare=lambda _:None,worker=worker,
        prices=suite.load_prices(ROOT),billing_provider=suite.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles)),
        secrets=(profile.api_key,),initial_concurrency=len(jobs),max_concurrency=len(jobs),
        docker_concurrency=1,show_progress=False,max_tokens=57000*len(jobs),max_balance_drop=str(min(left,Decimal("1.20"))),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(result.get("state"),result.get("stop_reason"),result.get("error_count"),"total USD",spent())
    if result["state"]!="completed" or result.get("error_count"):
        raise SystemExit(1)


if __name__=="__main__":
    main()
