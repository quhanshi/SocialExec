"""Resume only the two unstarted pairs and a new complete pair after a missing transport response."""
import argparse
from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path

from socialrsi.runtime.billing import BalanceBudget
from . import run as first

ROOT, HERE, STUDY = first.ROOT, first.HERE, first.STUDY
check, read, sha = first.check, first.read, first.sha256_file
FOLDER = ROOT/"runs/prefix/ct_expand_p53_continuation"
ORDER = first.ORDER[6:] + first.ORDER[4:6]
LIMITS = dict(first.LIMITS, max_tokens=300_000, max_provider_usd="0.19", max_balance_drop="0.19", max_requests=31)
FROZEN = {
    "frozen_manifest.json":"e6c2ff3b8cd6923f31762a057d72ce6fbb5abff13baa8bc1ff7b27abe4c7865d",
    "requests.jsonl":"31d46a0e34bf8a0e4387d581432ee2b116a9dba266e8d129288eb234b5d47dec",
    "episodes.jsonl":"9c5b2824b245254ded82594224a52a7b3acbcab33e315bcd4e83eccf6b173a67",
    "progress.json":"6c8593b8d658719dc20b4e22121b5e2235e67ef5b972921b10c508fe68890e91"
}


def tasks_for(prefix):
    check(all(sha(STUDY/k)==v for k,v in FROZEN.items()),"original batch changed")
    status=read(STUDY/"progress.json")
    check(status["state"]=="paused" and status["stop_reason"]=="missing_price_or_usage"
          and status["usage"]["requests"]==29 and status["completed"]==5,"unexpected source stop")
    original=first.tasks_for(prefix)
    tasks=original[6:]+[replace(original[0],repeat=first.FIRST+i) for i in (10,11)]
    attempted={q["record_key"] for q in first.p.read_jsonl(STUDY/"requests.jsonl")}
    check(attempted=={t.record_key for t in original[:6]} and
          not attempted.intersection(t.record_key for t in tasks),"cannot reopen an attempted record")
    return tasks


def budget(provider):
    # Validate the provider identity against the original baseline without modifying that ledger.
    old=BalanceBudget(STUDY,provider,first.LIMITS["max_balance_drop"])
    reading=provider.read()
    check(reading.unit==old.unit and old.unit.upper()=="USD" and
          old.initial-min(old.low,reading.remaining)+Decimal(LIMITS["max_balance_drop"])
          <Decimal(first.LIMITS["max_balance_drop"]), "insufficient remaining drawdown allowance")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true")
    live=parser.parse_args().live
    os.environ["SOCIALEXEC_STREAM"]="0"
    prefix,source=first.fixed.restore()
    tasks=tasks_for(prefix)
    inputs=first.matched_inputs(prefix)
    m=first.design(prefix,tasks,source)
    old=read(STUDY/"frozen_manifest.json")
    check(all(m[k]==old[k] for k in ("upstream","protocol_version","shell_workspaces","model","effort","budget",
                                      "docker_image_id","transport_streaming")) and inputs==read(STUDY/"inputs.json"),
          "continuation changed an experimental condition")
    check(all(m["hashes"][k]==v for k,v in old["hashes"].items()
              if k!=Path(first.__file__).resolve().relative_to(ROOT).as_posix()),"implementation drift")
    m["experiment_id"]="workspace/ct_expand_p53_continuation"
    m["extra"].update(first_repeat=tasks[0].repeat,order=list(ORDER),limits=LIMITS,first_batch=FROZEN)
    for path in (Path(__file__),HERE/"CONTINUATION.md"):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()]=sha(path)
    first.preflight(tasks,prefix,m,inputs,live,folder=FOLDER)
    if live:
        first.submit(tasks,prefix,m,inputs,folder=FOLDER,check_balance=budget)
    else:
        print("Six unattempted records. Same revision 11, same initial messages. Offline only.")


if __name__=="__main__":
    main()
