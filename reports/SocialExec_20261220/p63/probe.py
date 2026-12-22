"""Offline closed-loop evaluation of the visible proposal rule. No gateway calls.

All reference continuations reinitialize the registered native game. Only completed
actions and the currently visible projection enter the decision hypothesis. The
original random stream is preserved, including in paired alternate continuations.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from math import fsum
from types import SimpleNamespace

from reports.SocialExec_20261220.p60.verify import write
from reports.SocialExec_20261220.p61.verify import conditional_score
from reports.SocialExec_20261220.p62.verify import opening
from socialrsi.agents.social_tom.deliberation.decision_value import evidence_for
from socialrsi.experiments.social_review import native_action
from socialrsi.workspace.ct_offers import catalogue

from .run import HERE, ROOT, SIZES, STUDY, arm_for, check, p, previous, read, schedule, sha256_file
from .verify import CACHE, verified


def assert_current(name,batch):
    check(arm_for(name) == "SD", "Use a frozen candidate")
    m = read(STUDY / name / batch / "preview_manifest.json")
    check(m["extra"]["policy_sha256"] == previous.policy_digest(m), "Policy mismatch")
    check(all(sha256_file(ROOT/k) == h for k,h in m["hashes"].items()), "Policy or environment changed")
    check([t.manifest_entry() for t in schedule(name,batch)] == m["tasks"], "Different games")
    return m


def suggestion(engine,state,seat,i):
    projection = engine.shell_projection(state,seat,i)
    if engine.name in ("ct","hanabi"):
        projection["public_moves"] = engine.workspace_moves(state,seat)
    offers = (catalogue(projection["parameters"],projection["public_moves"],seat)
              if engine.name == "ct" else None)
    checks = evidence_for(engine.name, projection, SimpleNamespace(offer_data=offers))
    check(checks.excerpt in checks.note and 8 <= len(checks.excerpt) <= 180, "Missing short observation")
    check(not checks.reject(checks.suggestion) and not checks.reason(checks.suggestion)[0], "Self-contradiction")
    return checks


def finish(task, prefix=(), *, flip_start=False, observed=None, contrast=None):
    seat = task["evaluated_seat"]
    with opening(task) as (engine,state):
        actions = []
        while not engine.is_terminal(state):
            i = len(actions)
            if i < len(prefix):
                payload = prefix[i]
            else:
                checks = suggestion(engine,state,seat,i+1)
                payload = checks.suggestion
                if contrast is not None:
                    view = engine.shell_projection(state,seat,i+1)["parameters"]
                    payload = contrast(checks, view, i)
                if flip_start and not i:
                    check(engine.name == "rhs", "Opening bit is only defined for the binary game")
                    payload = {"action":1-payload["action"]}
            p.branch(engine,state,native_action(engine,state,seat,payload))
            actions.append(payload)
            if observed is not None and i < len(prefix):
                check(state.events == observed[:len(state.events)], "Changed public history")
        check(len(actions)>=len(prefix), "Game terminated before original history")
        result = engine.score(state)
        score = result["primary_score"]
        expected = conditional_score({**task, "primary_score":score, "parse_failed":result["parse_failed"]}, result)
        return dict(score=score, decisions=len(actions), expected=expected, termination=result["termination_reason"])


def rollout(name,batch):
    m = assert_current(name,batch)
    def play(task):
        result = finish(task)
        mirror = finish(task, flip_start=True) if task["benchmark"]=="rhs" else {}
        return dict(batch=batch, pair=task["pair_key"], policy=m["extra"]["policy_sha256"],
                    **result, flipped=mirror.get("score"), flipped_expected=mirror.get("expected"))

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(play,m["tasks"]))
    print(batch, "script only", sum(x["score"] for x in rows), "/", len(rows), flush=True)
    return rows


def decompose(name,batch):
    """V(prefix) follows the suggestion rule from that point onwards.

    If a submitted move equals the candidate, the value difference is identically zero.
    Otherwise recompute V(prefix + submitted action) on the same native opening.
    Differences telescope exactly to the measured episode minus the scripted episode.
    They do not estimate an LLM response to a counterfactual history.
    """
    m = assert_current(name,batch)
    data = verified(name,batch)
    root = STUDY/name/batch
    events = {row["pair_key"]:read(root/row["trace"])["events"] for row in p.read_jsonl(root/"episodes.jsonl")}
    def one(item):
        rec, task = item
        g = rec["game"]
        check(g["pair"] == task["pair_key"], "Decision order drift")
        line, differences, changes = [], [], []
        initial = current = finish(task)["score"]
        for d in rec["decisions"]:
            before = current
            line.append(json.loads(d["submitted"]))
            if not d["follows"]:
                after = finish(task, line, observed=events[g["pair"]])["score"]
                differences.append(dict(batch=batch,pair=g["pair"], decision=d["decision"],
                                        mechanism=d["mechanism"], candidate=d["candidate"],
                                        submitted=d["submitted"],review_change=d["changed"],
                                        before=current,after=after,delta=after-current))
                current = after
            if d["changed"]:
                # Both alternatives assume a scripted continuation. These contrasts overlap
                # and cannot be added to obtain the score of an unreviewed model.
                draft = before if d["draft_matches"] else finish(task,[*line[:-1],json.loads(d["draft"])])["score"]
                changes.append(dict(batch=batch,pair=g["pair"],decision=d["decision"],trigger=d["trigger"],
                                    draft=d["draft"],submitted=d["submitted"],candidate=d["candidate"],
                                    local_draft=d["local_before"],local_after=d["local_after"],
                                    end_draft=draft,end_after=current,delta=current-draft))
        check(current == g["score"] == initial + fsum(x["delta"] for x in differences),
              "Failure to reproduce the observed score")
        return differences, changes
    with ThreadPoolExecutor(max_workers=3) as pool:
        parts = list(pool.map(one, zip(data["records"],m["tasks"],strict=True)))
    return {"departures":[d for left,_ in parts for d in left], "review_branches":[d for _,right in parts for d in right]}


def audit_choices(name,batches):
    for batch in batches:
        data = verified(name,batch)
        file = CACHE / name / "alternatives" / (batch+".json")
        identity = dict(**data["inputs"], probe=sha256_file(HERE/"probe.py"))
        if not file.exists() or read(file)["inputs"] != identity:
            result = decompose(name,batch)
            p.save_snapshot(file,dict(inputs=identity,**result))
        rows = read(file)
        print(batch,len(rows["departures"]),"departures",len(rows["review_branches"]),"review changes",flush=True)
    if set(batches)=={b for b in SIZES if (STUDY/name/b/"progress.json").exists()}:
        for table in ("departures","review_branches"):
            combined = [r for batch in batches for r in read(CACHE/name/"alternatives"/(batch+".json"))[table]]
            if combined:
                write(HERE/name/(table+".csv"), combined)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate")
    cli.add_argument("--decompose", action="store_true")
    cli.add_argument("--batches",nargs="+",choices=tuple(SIZES))
    args = cli.parse_args()
    if args.decompose:
        audit_choices(args.candidate,args.batches or [b for b in SIZES if (STUDY/args.candidate/b/"progress.json").exists()])
    else:
        rows = [r for b in SIZES for r in rollout(args.candidate,b)]
        write(HERE/args.candidate/"script.csv", rows)
