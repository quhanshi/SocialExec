"""One network attempt per missing draft or explicit error-only repair. Never optimize on score."""
import argparse
import ast
import asyncio
from functools import partial
import json
import os

from openai import AsyncOpenAI
from socialrsi.adapters.models.sanitization import sanitize_dsml_text
from socialrsi.runtime.accounting import normalize_usage
from socialrsi.runtime.transport import raw_chat, raise_provider_failure
from .generate import (RULES, SYSTEM, HERE, ROOT, RUN, Draft, digest, save_snapshot, source_from,
                       suite, sha256_file, AdaptivePoolScheduler)

REPAIR = """You repair one Python program. Only address the reported execution or truncation error.
Do not change the strategy, train a model, or give advice. Return exactly one JSON object {"edits":[{"find":"...","replace":"..."}]}.
Each find must be a unique literal substring of the supplied Python source. Use small exact edits.
If truncated, replace the incomplete tail with a complete valid ending. No Markdown fences."""
ISSUES = {
    "ct-01": "TypeError: unhashable type: 'list' in decide at line 87 calling _frontiers_cached(board). Board is a JSON array of arrays.",
    "hanabi-01": "Output ended with finish_reason=length in the middle of a list comprehension. Complete the file.",
}


def read(file):
    return json.loads(file.read_bytes())


def job(task):
    key = task.record_key
    parent = HERE/"programs"/(key+".json")
    if not parent.exists():
        if any(json.loads(l)["record_key"] == key and json.loads(l)["ok"]
               for l in (RUN/"requests.jsonl").read_text().splitlines()):
            raise ValueError("A response already exists")
        return "programs", SYSTEM, RULES[task.benchmark], None
    base = read(parent)
    if key not in ISSUES:
        raise ValueError("No registered error for " + key)
    source = base["source"].removeprefix("\x60\x60\x60python\n")
    prompt = RULES[task.benchmark] + "\nError:\n" + ISSUES[key] + "\nSource:\n" + source
    return "repairs", REPAIR, prompt, base


def repaired(raw, base):
    text = raw.strip().removeprefix("\x60\x60\x60json").removesuffix("\x60\x60\x60").strip()
    edits = json.loads(text)["edits"]
    src = base["source"].removeprefix("\x60\x60\x60python\n")
    for edit in edits:
        if not edit["find"] or src.count(edit["find"]) != 1:
            raise ValueError("Edit does not identify one span")
        src = src.replace(edit["find"], edit["replace"], 1)
    if not edits:
        raise ValueError("No edits returned")
    return src


async def request(profile, task, system, user):
    # Same wire fields as ToolChat, but no duplicate charge risk from automatic timeout retries.
    async with AsyncOpenAI(api_key=profile.api_key, base_url=profile.base_url,
                           timeout=480.0, max_retries=0) as client:
        result = await raw_chat(client, dict(model=task.model,
            messages=[{"role":"system","content":system}, {"role":"user","content":user}],
            reasoning_effort=task.reasoning_effort, max_tokens=task.max_tokens), max_retries=0, role="evaluated")
        raise_provider_failure(result, model=task.model)
        data = result["dumped"]
        choice = data["choices"][0]
        return dict(text=sanitize_dsml_text(choice["message"].get("content") or ""),
                    finish_reason=choice["finish_reason"], usage=normalize_usage(data.get("usage") or {}))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batch")
    cli.add_argument("keys", nargs="+")
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    if not args.batch.isalnum() or len(set(args.keys)) != len(args.keys):
        raise ValueError("Batch or draft keys invalid")
    root = RUN.parent/args.batch
    tasks = [Draft(k.split("-")[0], int(k.split("-")[1])) for k in args.keys]
    preview = HERE/(args.batch+".json")
    if not args.live:
        entries=[]
        for t in tasks:
            target,sys,user,base = job(t)
            if t.sample not in range(1,4) or (HERE/target/(t.record_key+".json")).exists():
                raise ValueError("Refusing to replace a frozen program")
            entries.append(dict(record_key=t.record_key, target=target, system=sys, user=user,
                                parent=base["sha256"] if base else None, model=t.model,
                                max_tokens=t.max_tokens, reasoning_effort=t.reasoning_effort))
        save_snapshot(preview,dict(experiment_id="workspace/p64", protocol_version="recovery_v1",
            tasks=entries, timeout=480, retries=0, source=sha256_file(HERE/"recover.py")))
        print([(d["record_key"],d["target"]) for d in entries])
        return
    m=read(preview)
    by_key={d["record_key"]:d for d in m["tasks"]}
    assert [t.record_key for t in tasks]==list(by_key)
    assert m["source"]==sha256_file(HERE/"recover.py")
    creds,profiles=suite.load_gateway_credentials_checked(tasks)
    profile,=profiles

    def worker(t, scheduler):
        key=t.record_key
        d=by_key[key]
        assert (t.model,t.max_tokens,t.reasoning_effort)==(d["model"],d["max_tokens"],d["reasoning_effort"])
        outfile=root/"responses"/(key+".json")
        target=HERE/d["target"]/(key+".json")
        if outfile.is_file():
            ans=read(outfile)
        else:
            if target.exists():
                raise ValueError("Target already exists")
            ans=asyncio.run(request(profile,t,d["system"],d["user"]))
            save_snapshot(outfile,ans)
        raw=ans["text"]
        if d["parent"]:
            base=read(HERE/"programs"/(key+".json"))
            assert d["parent"]==digest(base["source"])
            source=repaired(raw,base)
        else:
            assert d["system"] == SYSTEM and d["user"] == RULES[t.benchmark]
            source=source_from(raw)
        try:
            ast.parse(source)
            syntax="ok"
        except SyntaxError as exc:
            syntax=f"{exc.msg} at line {exc.lineno}"
        entry=dict(record_key=key,benchmark=t.benchmark,model=t.model,sample=t.sample,
                   reasoning_effort=t.reasoning_effort,max_tokens=t.max_tokens,sha256=digest(source),
                   syntax=syntax,raw_sha256=digest(raw),model_calls=1,finish_reason=ans["finish_reason"],
                   usage=ans["usage"],prompt_sha256=digest(d["system"]+"\n"+d["user"]),
                   parent=d["parent"],batch=args.batch)
        save_snapshot(target,dict(format="socialrsi.frozen.v1", **entry, source=source))
        print(key,syntax,entry["finish_reason"],entry["sha256"][:12],flush=True)
        return suite._with_request_cost(entry)

    result=suite.execute_batch(tasks=tasks,run_dir=root,frozen=m,worker=worker,prepare=lambda _:None,
        prices=suite.load_prices(ROOT),billing_provider=suite.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles)),
        secrets=(profile.api_key,),initial_concurrency=len(tasks),max_concurrency=len(tasks),
        show_progress=False,max_tokens=50000*len(tasks),max_balance_drop="1.0",
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(result["state"],result.get("stop_reason"),result.get("usage"))
    if result["state"]!="completed":
        raise SystemExit(1)


if __name__=="__main__":
    main()
