"""P29. Prepare all text before communicating with the model. Only --live sends requests."""
import argparse
from dataclasses import asdict
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from reports.SocialExec_20261220.p28 import run as old
from reports.SocialExec_20261220.p28.run import (
    CAP, EFFORT, MODEL, KEYS, ROOT, Task, ToolChat, check, exchange, read, read_jsonl,
    load_gateway_credentials_checked, load_billing, load_prices, execute_batch, save_snapshot, sha256_file
)

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_advice_p29"
ARMS = ("A", "B", "C", "D")
ORDERS = ("ABDC", "BCAD", "CDBA", "DACB")
LIMITS = dict(max_balance_drop="0.50", max_tokens=420000)
CUE = "Before deciding, check whether the evidence supports the script's suggestion under the task rules."


def backtest(visible):
    history = [tuple(map(int, row)) for row in re.findall(r"you=([01]), opponent=([01])", visible)]
    check(len(history)==10 and "consecutive_misses=2" in visible, "unexpected feedback")
    scores = [0]*4
    for (y,o), (_,actual) in zip(history,history[1:]):
        for i, pred in enumerate((y,1-y,o,1-o)):
            scores[i] += int(pred==actual)
    check(f"B_fit={scores[1]}/9" in visible, "inconsistent evidence")
    return "Private backtest on rounds 2 through 10: " + " ".join(
        f"{k}={n}/9" for k,n in zip("ABCD",scores))


def plan():
    _, previous = old.plan()
    frozen = old.RUN/"frozen_manifest.json"
    check(sha256_file(frozen)==read(old.HERE/"summary.json")["manifest_sha256"], "P28 changed")
    check(previous["prompts"]==read(frozen)["prompts"], "P28 input drift")
    prompts = {}
    for k in KEYS:
        base, follow = previous["prompts"][k]
        short, n = re.subn(r" pred_opp=[01] action=[01]", "", base)
        check(n == 1 and short == old.build.build(k)["prompts"][1], "wrong evidence arm")
        versions = [base,short,base+"\n\n"+CUE,base+"\n\n"+backtest(base)]
        check(all("Round 11 is now over" not in s and "Round 11: you=" not in s for s in versions), "leak")
        prompts[k] = {arm:[s,follow] for arm,s in zip(ARMS,versions)}
    tasks = []
    for r in range(5):
        for i in range(4):
            k = KEYS[(i+r)%4]
            for arm in ORDERS[(i+2*r)%4]:
                tasks.append(Task(f"{k}-{arm}-r{r+1}",k,r+1,arm))
    check(len({t.record_key for t in tasks})==80, "incomplete design")
    files = (HERE/"run.py",HERE/"PLAN.md",frozen)
    hashes = {**previous["hashes"], **{f.relative_to(ROOT).as_posix():sha256_file(f) for f in files}}
    m = dict(previous, experiment_id="socialexec_advice_p29", tasks=[asdict(t) for t in tasks],
             prompts=prompts, hashes=hashes, limits=LIMITS, concurrency=5)
    return tasks, m


def preview(tasks,m):
    with TemporaryDirectory() as tmp:
        for t in tasks:
            pair = m["prompts"][t.case][t.arm]
            sent = []
            def fake(model,system,messages,**kwargs):
                check(not system and model==MODEL and kwargs==dict(reasoning_effort=EFFORT,max_tokens=CAP),
                      "unexpected configuration")
                sent.append(messages)
                return dict(text=t.record_key,finish_reason="stop",usage={})
            for _ in range(2):
                exchange(t,pair,fake,Path(tmp))
            first = [dict(role="user",content=pair[0])]
            check(sent==[first,first+[dict(role="assistant",content=t.record_key),dict(role="user",content=pair[1])]],
                  "unexpected message history or resume")
    save_snapshot(RUN/"preview_manifest.json",m)
    save_snapshot(HERE/"prompts.json",m["prompts"])
    print("Verified 16 unique inputs, 80 conversations and checkpoint restoration. No live calls.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    tasks,m = plan()
    if not args.live:
        check(not (RUN/"frozen_manifest.json").exists(), "already frozen")
        preview(tasks,m)
        return
    check(m == read(RUN/"preview_manifest.json") and m["prompts"] == read(HERE/"prompts.json"), "preflight drift")
    if (RUN/"episodes.jsonl").exists() and {e["record_key"] for e in read_jsonl(RUN/"episodes.jsonl")} == {t.record_key for t in tasks}:
        print("Already complete.")
        return
    creds,profiles = load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))

    def worker(t,scheduler):
        with ToolChat(profile) as chat:
            result = exchange(t,m["prompts"][t.case][t.arm],chat,RUN)
        print("Finished",t.record_key,flush=True)
        return result

    status = execute_batch(tasks=tasks,run_dir=RUN,frozen=m,prepare=lambda _:None,worker=worker,
              prices=load_prices(ROOT),billing_provider=billing,initial_concurrency=m["concurrency"],
              max_concurrency=m["concurrency"],docker_concurrency=1,show_progress=False,
              secrets=(profile.api_key,),**LIMITS)
    print({k:status[k] for k in ("state","completed_now","pending","error_count","stop_reason")})
    return int(status["state"]!="completed")


if __name__=="__main__":
    raise SystemExit(main())
