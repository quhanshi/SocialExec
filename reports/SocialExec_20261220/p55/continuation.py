"""Only the 13 never-started CT slots, after a transport timeout. No retry of any started task."""
import argparse
from copy import deepcopy
from decimal import Decimal
import os
from pathlib import Path

from socialrsi.runtime.billing import BalanceBudget
from . import run as first
from .run import (HERE, ROOT, p, check, read, sha, sources, ACTIVE_REQUEST,
                  AdaptivePoolScheduler, partial)

STUDY = first.folder("ct")
FOLDER = STUDY.with_name(STUDY.name + "_continuation")
TIMEOUT = 420
LIMITS = dict(first.LIMITS["ct"], max_requests=78, max_tokens=270000,
              max_balance_drop="0.18", max_provider_usd="0.18")
FROZEN = {
    "frozen_manifest.json": "ebf55794a0fd57162a823f5ef7bacce5fd32b71307ef786fbae5b30bef7bd021",
    "requests.jsonl": "e182661aa30374acdedb29e7eb0ffa59b81ac87d82b72820004c990d76524e43",
    "episodes.jsonl": "1370662aed874880f4e1d5fe57973867760e12d338995b388f7129adab14d857",
    "progress.json": "4315fa1ff3142e728b8e7281605e293b4f6dc1fe3207099aacceb03bafcb929a"
}


def subset(tasks):
    check(all(sha(STUDY/f)==h for f,h in FROZEN.items()), "first batch changed")
    status = read(STUDY/"progress.json")
    q = list(p.read_jsonl(STUDY/"requests.jsonl"))
    check(status["state"]=="paused" and not status["active"] and status["completed"]==2 and
          status["stop_reason"]=="missing_price_or_usage" and len(q)==6 and
          not q[-1]["ok"] and q[-1]["status_code"] is None and
          179 < q[-1]["latency_s"] < 181, "unexpected technical stop")
    check(len(tasks)==16 and len({t.record_key for t in tasks})==16 and
          {r["record_key"] for r in q}=={t.record_key for t in tasks[:3]}, "attempted tasks")
    u, prior = status["usage"], first.LIMITS["ct"]
    reserve = prior["per_decision"]
    check(u["requests"]+LIMITS["max_requests"] <= prior["max_requests"] and
          u["input_tokens"]+u["output_tokens"]+reserve["max_tokens"]+LIMITS["max_tokens"] <= prior["max_tokens"] and
          Decimal(str(u["provider_reported_usd"]))+Decimal(reserve["max_provider_usd"])+
          Decimal(LIMITS["max_provider_usd"]) <= Decimal(prior["max_provider_usd"]), "remaining budget")
    return tasks[3:]


def design(source, tasks):
    m = deepcopy(source)
    m["experiment_id"] += "_continuation"
    m["episodes"] = len(tasks)
    m["paired_units"] = len({t.pair_key for t in tasks})
    m["keys"] = [t.record_key for t in tasks]
    m["tasks"] = [t.manifest_entry() for t in tasks]
    check(m["tasks"]==source["tasks"][3:] and m["keys"]==source["keys"][3:], "slot drift")
    m["extra"].update(limits=LIMITS, first_batch=FROZEN, client_timeout_s=TIMEOUT,
                      opening_hashes={k:source["extra"]["opening_hashes"][k] for k in m["keys"]})
    for f in (Path(__file__),HERE/"CONTINUATION.md"):
        m["hashes"][f.resolve().relative_to(ROOT).as_posix()] = sha(f)
    return m


def preflight(live):
    check(not any((FOLDER/f).exists() for f in FROZEN), "continuation already started")
    prefixes, tasks, source = first.plan("ct")
    openings = read(STUDY/"openings.json")
    source["extra"]["opening_hashes"] = {k:p._digest(v) for k,v in openings.items()}
    check(source==read(STUDY/"preview_manifest.json")==read(STUDY/"frozen_manifest.json"), "original inputs changed")
    tasks = subset(tasks)
    m = design(source,tasks)
    firsts = {t.record_key:openings[t.record_key] for t in tasks}
    if live:
        check(firsts==read(FOLDER/"openings.json") and m==read(FOLDER/"preview_manifest.json"), "preflight mismatch")
    else:
        for t in tasks:
            row, turns = first.play(t,prefixes[t.item_payload["case"]],m,first.probe(t))
            check(row["valid"] and row["score"] is not None and turns[0]["first"]==firsts[t.record_key],
                  "different initial message or tools")
            check(all(e["result_delivered"] and not e["exit_code"] for e in
                      turns[0]["audit"].get("bash_audit",[])), "scripted exercise failed")
        p.save_snapshot(FOLDER/"openings.json",firsts)
        p.save_snapshot(FOLDER/"preview_manifest.json",m)
    print("Matched",len(tasks),"untouched slots and",sources(FOLDER,m,snapshot=live),"source hashes",flush=True)
    return prefixes,tasks,m


def submit(prefixes,tasks,m):
    check(not read(first.folder("rhs")/"progress.json")["active"], "RHS still active")
    creds,profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    provider = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    old = BalanceBudget(STUDY,provider,first.LIMITS["ct"]["max_balance_drop"])
    reading = provider.read()
    check(reading.unit==old.unit and old.unit.upper()=="USD" and
          old.initial-min(old.low,reading.remaining)+Decimal(LIMITS["max_balance_drop"]) <
          Decimal(first.LIMITS["ct"]["max_balance_drop"]), "insufficient remaining balance allowance")
    started = set()

    def worker(t,scheduler):
        check(t.record_key not in started, "whole-task retry")
        started.add(t.record_key)
        with p.ToolChat(profile) as chat, first.prior.caps(ACTIVE_REQUEST.get().journal, LIMITS):
            # SDK client option only, never forwarded as a model parameter.
            chat._client = chat._client.with_options(timeout=float(TIMEOUT))
            row,turns = first.play(t,prefixes[t.item_payload["case"]],m,chat,
                                   semaphore=scheduler.docker_semaphore,live=True)
        p.save_snapshot(FOLDER/row["trace"],dict(**row,turns=turns))
        print(3+len(started),t.item_id,t.arm_alias,row["score"],row["model_calls"],
              row["input_tokens"]+row["output_tokens"],flush=True)
        return row

    s = p.execute_batch(tasks=tasks,run_dir=FOLDER,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0),
        max_tokens=LIMITS["max_tokens"],max_balance_drop=LIMITS["max_balance_drop"])
    print(s["state"],s["stop_reason"],s["usage"]["requests"],flush=True)
    return int(s["state"]!="completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    live = parser.parse_args().live
    os.environ["SOCIALEXEC_STREAM"] = "0"
    study = preflight(live)
    return submit(*study) if live else 0


if __name__=="__main__":
    raise SystemExit(main())
