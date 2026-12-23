"""Six authorized live decisions. Compare the first request to the offline preview before dispatch."""
from __future__ import annotations

import argparse
from functools import partial
import json
import os
from pathlib import Path
from urllib.parse import urlparse

from .design import (AdaptivePoolScheduler, GAMES, HERE, ROOT, RUN, digest,
                     read, save_snapshot, sha256_file, suite)
from .probe import decide, prepare_probes


def failed_writes(folder, jobs):
    rows=[json.loads(s) for s in (folder/"attempt_errors.jsonl").read_text(encoding="utf-8").splitlines()]
    keys={row["record_key"] for row in rows}
    if len(rows)!=len(keys) or not keys or not keys<={"rhs-empty","ct-empty","ct-preloaded"}:
        raise ValueError("Outside the approved recovery scope")
    if not all(row["error_type"]=="TypeError" and "'dict' and 'list'" in row["error"]
               and "manual_writes" in row["traceback"] for row in rows):
        raise ValueError("Only recover the manual file audit bug")
    saved={p.stem for p in (folder/"checks").glob("*.json")}
    if saved & keys or keys | saved != {j.record_key for j in jobs}:
        raise ValueError("Unexpected original decision set")
    return [j for j in jobs if j.record_key in keys]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover",action="store_true",help="Only repeat missing manual-file audit records")
    args=parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    spec,all_jobs,conditions,templates,image=prepare_probes()
    original=RUN/"probe"
    jobs=failed_writes(original,all_jobs) if args.recover else all_jobs
    folder=RUN/"probe_retry" if args.recover else original
    if (folder/"requests.jsonl").exists():
        raise ValueError("No additional paid attempts")
    preview=read(HERE/("probe_retry_plan.json" if args.recover else "probe_plan.json"))
    if args.recover and preview["starts"]!=read(HERE/"probe_plan.json")["starts"]:
        raise ValueError("Recovery prompts changed")
    starts=preview.pop("starts")
    if preview!=spec or len(all_jobs)!=6 or set(starts)!={j.record_key for j in all_jobs}:
        raise ValueError("Changed probe inputs")
    spec.update(starts=starts,driver=sha256_file(Path(__file__)),scheduled=[j.record_key for j in jobs])
    credentials,profiles=suite.load_gateway_credentials_checked(jobs)
    profile,=profiles
    remote=urlparse(profile.base_url)
    if remote.scheme!="https" or remote.hostname!="api.galaxywaveai.com":
        raise ValueError("Unapproved inference route")

    def worker(job,scheduler):
        out=folder/"checks"/(job.record_key+".json")
        if out.is_file():
            raise ValueError("No repeated sample")
        with suite.ToolChat(profile) as client:
            first=True
            def chat(model,system,messages,**kw):
                nonlocal first
                if first:
                    expected=starts[job.record_key]["prompt"]
                    if digest(system+json.dumps(messages,ensure_ascii=False))!=expected:
                        raise ValueError("Prompt differs from offline verification")
                    first=False
                return client(model,system,messages,**kw)
            row=decide(job,conditions[job.game],templates[job.game] if job.arm=="preloaded" else None,
                       image,chat,scheduler.docker_semaphore)
        assert row["view_sha256"]==starts[job.record_key]["view"]
        record=suite._with_request_cost(row)
        save_snapshot(out,record)
        print(job.record_key,row["valid"],row["move"],row["agrees"],row["manual_shell"],flush=True)
        return record

    status=suite.execute_batch(tasks=jobs, run_dir=folder, frozen=spec, prepare=lambda _:None,worker=worker,
        prices=suite.load_prices(ROOT),secrets=(profile.api_key,),
        billing_provider=suite.load_billing(ROOT,credentials,evaluated_credentials=tuple(profiles)),
        initial_concurrency=len(jobs),max_concurrency=len(jobs),docker_concurrency=3,show_progress=False,
        max_tokens=180000,max_balance_drop="0.80",
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(status["state"],status.get("error_count"),status.get("usage"))
    if status["state"]!="completed" or status.get("error_count"):
        raise SystemExit(1)
    rows=[dict(read((folder if j in jobs else original)/"checks"/(j.record_key+".json")),
               wave=(folder if j in jobs else original).name) for j in all_jobs]
    for g in GAMES:
        empty,preloaded=(r for r in rows if r["game"]==g)
        assert empty["view_sha256"]==preloaded["view_sha256"]
    waves={f.name:read(f/"progress.json")["usage"] for f in (original,folder)}
    save_snapshot(HERE/"probes.json",dict(results=rows,usage=waves,
                  recording_errors=spec["scheduled"] if args.recover else []))


if __name__=="__main__":
    main()
