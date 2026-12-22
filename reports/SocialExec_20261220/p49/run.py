"""Separate price-budget feasibility trial. No model calls without --live."""
import argparse
from contextlib import contextmanager
from decimal import Decimal
import os
from pathlib import Path

from reports.SocialExec_20261220.p47 import run as prior
from reports.SocialExec_20261220.p47.select import ROOT, check, read, frozen, sha256_file, A, V

HERE = Path(__file__).resolve().parent
STUDY = ROOT/"runs/ct/ct_price_p49"
p, native = prior.p, prior.native
LIMITS = dict(max_requests=20, max_provider_usd="0.04", max_balance_drop="0.06", max_tokens=160_000)


def stop(usage):
    if usage["requests"] >= LIMITS["max_requests"]:
        return "request_limit_reached"
    if usage["requests"] and (usage["unpriced_requests"] or usage["rejected_unreported"] or
                              usage["estimated_usd"] or usage["cost_usd"] is None or usage["unknown_usage"]):
        return "missing_price_or_usage"
    if Decimal(str(usage["provider_reported_usd"])) >= Decimal(LIMITS["max_provider_usd"]):
        return "provider_price_reached"
    return None


@contextmanager
def price_cap(journal):
    previous = journal.admission
    check(callable(previous),"runtime admission missing")
    journal.admission = lambda: previous() or stop(journal.snapshot())
    try:
        yield
    finally:
        journal.admission = previous


def jobs():
    items=[]
    for row in frozen():
        if row["item"]!="ct_b28":
            continue
        for task in native.planned(row):
            root=STUDY/f"{len(items)+1:02d}_{'base' if task.arm_alias==A else 'v45'}"
            items.append((row,task,root))
    check([t.arm_alias for _,t,_ in items]==[A,V,V,A] and len({t.pair_key for _,t,_ in items})==1,
          "start or order mismatch")
    return items


def prepare(row,task,root,live):
    src=prior.folder(row,task)
    m=prior.manifest(row,task)
    opening=read(src/"opening.json")
    m["extra"]["opening_hashes"]={task.record_key:p._digest(opening)}
    check(m==read(src/"frozen_manifest.json") and m==read(src/"preview_manifest.json"),"P47 protocol drift")
    m["extra"].update(per_episode_limits=LIMITS,original_manifest_sha256=sha256_file(src/"frozen_manifest.json"),
                      checkpoint_on_budget=False,study="p49_price")
    for f in (HERE/"PLAN.md",Path(prior.__file__),Path(__file__)):
        m["hashes"][f.resolve().relative_to(ROOT).as_posix()]=sha256_file(f)
    if live:
        check(m==read(root/"preview_manifest.json") and opening==read(root/"opening.json"),"preflight mismatch")
    else:
        check(not (root/"frozen_manifest.json").exists(),"preserve existing trial")
        result,trace,trial=native.episode(task,m)
        check(trial==opening and result["termination_reason"]=="withdrawn" and
              result["tool_calls"]==int(task.arm_alias==V),"preview drift")
        if task.arm_alias==V:
            check(trace["turns"][0]["audit"]["forecast"]["primary"]=="probe","missing workspace")
        p.save_snapshot(root/"preview_manifest.json",m)
        p.save_snapshot(root/"opening.json",opening)
    return m


def submit(task,root,m):
    creds,profiles=p.load_gateway_credentials_checked([task])
    profile,=profiles
    billing=p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))

    def worker(t,scheduler):
        journal=prior.base.ACTIVE_REQUEST.get().journal
        with price_cap(journal),p.ToolChat(profile) as chat:
            rec,_,_=native.episode(t,m,root,chat,scheduler.docker_semaphore)
        print(root.name,rec["primary_score"],rec["model_calls"],rec["input_tokens"]+rec["output_tokens"],flush=True)
        return rec

    return p.execute_batch(tasks=[task],run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=billing,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        max_tokens=LIMITS["max_tokens"],max_balance_drop=LIMITS["max_balance_drop"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args=parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"]="0"
    queue=[(task,root,prepare(row,task,root,args.live)) for row,task,root in jobs()]
    if not args.live:
        print("4 identical P47 input checks, no gateway requests")
        return
    failures=0
    for t,root,m in queue:
        if any((root/n).exists() for n in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")):
            print(root.name,"already attempted, skipping")
            continue
        status=submit(t,root,m)
        print(root.name,status["state"],status["stop_reason"],status["usage"]["requests"],flush=True)
        reason=status["stop_reason"]
        failures=failures+1 if status["error_count"] or reason=="missing_price_or_usage" else 0
        if failures>=2 or reason not in (None,"missing_price_or_usage","token_budget_reached","provider_price_reached",
                                          "balance_budget_reached","request_limit_reached"):
            break


if __name__=="__main__":
    main()
