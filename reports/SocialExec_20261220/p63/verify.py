"""P63 independent native replay, visible evidence, continuity and request reconciliation."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path

from reports.SocialExec_20261220.p61 import verify as audit
from reports.SocialExec_20261220.p62 import verify as legacy
from socialrsi.agents.social_tom.deliberation.decision_value import evidence_for

from . import resume_text
from .run import (ARMS, BASE, HERE, MODEL, ROOT, SIZES, STUDY, arm_for, check, manifest, p,
                  previous, prior_openings, read, schedule, sha256_file)

CACHE = STUDY / "verified"


def signature(name, batch):
    root = STUDY / name / batch
    m = read(root / "frozen_manifest.json")
    return dict(candidate=name, batch=batch, policy_sha256=previous.policy_digest(m),
                **legacy.hashes(root), balance_sha256=sha256_file(root / "balance.json"),
                verifier={f.name if f.parent == HERE else f.parent.name+"/"+f.name:sha256_file(f)
                          for f in (Path(__file__), HERE/"resume_text.py", legacy.HERE/"verify.py",
                                    audit.HERE/"verify.py", audit.HERE/"diagnose.py")})


def continuity(root, entries):
    """Compare complete decisions, not just counts, to the immutable pre-pause copy."""
    batch = root.name
    original = resume_text.PREFIX / batch
    for key, digest in read(resume_text.PREFIX / "cut.json").items():
        if key.startswith(batch + "/"):
            check(sha256_file(resume_text.PREFIX / key) == digest, "Changed prefix")
    for name in ("requests.jsonl", "episodes.jsonl"):
        if (original/name).exists():
            check((root/name).read_bytes().startswith((original/name).read_bytes()), "Discarded ledger prefix")
    frozen = read(original/"balance.json")
    final = read(root/"balance.json")
    before, credit = resume_text.allowance(batch)
    check(all(frozen[k] == final[k] for k in ("initial", "source_id", "account_id", "unit"))
          and Decimal(final["limit"]) == before + credit, "Invalid concurrent spend attribution")
    counts = []
    for f in sorted((original / "checkpoints").glob("*.json")):
        cp = read(f)["data"]
        _, key, seat, digest = cp["identity"]
        check(entries[key]["evaluated_seat"] == seat and sha256_file(root/"frozen_manifest.json") == digest,
              "Checkpoint identity changed")
        trace = read(root / entries[key]["trace"])
        count = len(cp["turns"])
        check(trace["turns"][:count] == cp["turns"], "An earlier decision was replaced")
        counts.append(count)
    return dict(episodes=len(counts), turns=sum(counts), other_spend=str(credit))


def inputs(name, batch):
    root = STUDY / name / batch
    m = read(root / "frozen_manifest.json")
    tasks = schedule(name, batch)
    current = manifest(name, batch, tasks)
    cfg = m["extra"]
    current["extra"]["openings"] = cfg["openings"]
    check(m == current == read(root / "preview_manifest.json") and set(cfg["openings"]) == set(m["keys"]),
          "Task, source or treatment drift")
    if name == BASE:
        prior = prior_openings(batch)
        check(all(prior[k] == x for k,x in cfg["openings"].items()), "Changed native text prompt")
    for other in SIZES:
        path = STUDY/name/other/"preview_manifest.json"
        check(path.is_file() and previous.policy_digest(read(path)) == cfg["policy_sha256"],
              "Missing preflight or different policy across panels")
    summary = read(root/"progress.json")
    rows = list(p.read_jsonl(root/"episodes.jsonl"))
    entries = {r["record_key"]:r for r in rows}
    check(summary["state"] == "completed" and summary["completed"] == len(entries) == len(rows) == SIZES[batch]
          and set(entries) == set(m["keys"]), "Incomplete, unexpected or duplicate game")
    ledger = list(p.read_jsonl(root/"requests.jsonl"))
    audit.check_ledger(summary, ledger)
    requests = defaultdict(list)
    for x in ledger:
        check(x["evaluated_model"] == MODEL and x["record_key"] in entries, "Unregistered request")
        requests[x["record_key"]].append(x)
    resumed = {}
    if name == BASE and batch in resume_text.ORDER:
        resumed = continuity(root, entries)
    else:
        check(Decimal(summary["balance"]["limit"]) == Decimal(cfg["max_balance_drop"]), "Charge guard changed")
    check(summary["usage"]["accounted_usd"] <= float(cfg["max_balance_drop"]), "Job overspent")
    return m, entries, requests, resumed


def inspect(root, m, task, row, requests):
    arm = arm_for(root.parent.name)
    # The older verifier expects a manifest containing both arms.
    paired = {**m, "extra":{**m["extra"], "control_revision":{arm:m["extra"]["control_revision"]}}}
    item = legacy.verify_game(root, paired, task, row, requests, builder=evidence_for)
    if arm == "SD":
        trace = read(root / row["trace"])
        for step, t in zip(item["decisions"], trace["turns"], strict=True):
            checks = t["audit"]["deliberation"]["visible_checks"]
            candidate = checks["candidate"]
            step.update(mechanism=checks["mechanism"], candidate=json.dumps(candidate, separators=(",",":")),
                        draft_matches=json.loads(step["draft"]) == candidate,
                        follows=json.loads(step["submitted"]) == candidate)
    return item


def verify(name, batch):
    root = STUDY / name / batch
    m, entries, requests, resumed = inputs(name,batch)

    def one(task):
        key = task["record_key"]
        return inspect(root, m, task, entries[key], requests[key])

    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(one, m["tasks"]))
    data = dict(inputs=signature(name,batch), records=records, resumed=resumed)
    p.save_snapshot(CACHE / name / (batch+".json"), data)
    print("Verified", name, batch, len(records), "games", sum(r["game"]["turns"] for r in records),
          "decisions", flush=True)


def verified(name,batch):
    root = STUDY/name/batch
    data = read(CACHE / name / (batch+".json"))
    check(data["inputs"] == signature(name,batch), "Replay inputs changed")
    entries = {r["record_key"]:r for r in p.read_jsonl(root/"episodes.jsonl")}
    expected = {t.record_key for t in schedule(name,batch)}
    seen = set()
    for item in data["records"]:
        g = item["game"]
        key = g["pair"]+"::"+ARMS[arm_for(name)]
        check(g["arm"] == arm_for(name) and key in entries and key not in seen
              and entries[key]["primary_score"] == g["score"] and g["batch"] == batch
              and sha256_file(root / entries[key]["trace"]) == g["trace_sha256"], "Replay record drift")
        seen.add(key)
    check(seen == expected == set(entries), "Missing verified game")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate")
    cli.add_argument("batches", choices=tuple(SIZES), nargs="+")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    for batch in args.batches:
        verify(args.candidate, batch)
