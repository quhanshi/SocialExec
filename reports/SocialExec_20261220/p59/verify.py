"""Recompute P58/P59 without gateway calls. Replays native decisions using screen data only."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import csv
import json
from math import fsum
from pathlib import Path

from socialrsi.experiments.social_review import (
    ARMS, ROOT, p, check, fixed_outcome, judgment, native_action, read,
)
from reports.SocialExec_20261220.p59.recover import P58, load_cases

HERE = Path(__file__).resolve().parent
CONFIG = {"p58": P58, "p59": ROOT/"runs/prefix/socialexec_r15_p59"}


def write(path, records):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def resolve(prefix, history, seat, draft):
    with p.replay(prefix.source, history) as (adapter, state):
        return p.branch(adapter, state, native_action(adapter, state, seat, draft))


def effects(game, outcome):
    if not outcome:
        return None, None, None
    if game == "hanabi":
        return outcome["focal_points"] + (outcome["partner_points"] or 0), outcome["life_delta"], outcome["critical_discards"]
    return outcome["payoff" if game == "rhs" else "terminal_score"], None, None


def action_label(action):
    return json.dumps(action, separators=(",", ":"), sort_keys=True) if action else None


def verify_turns(row, prefix, cap):
    game, seat = row["benchmark"], row["evaluated_seat"]
    detail = []
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        for i, turn in enumerate(row["turns"]):
            snap = p._snapshot(adapter, state, seat)
            check(p._digest(asdict(snap.view)) == turn["visible_sha256"], "Visible state mismatch")
            check(all(r["requested_max_tokens"] == cap for r in turn["call_records"]), "Request cap changed")
            audit = turn["audit"]
            review = audit["decision_review"]
            draft = review.get("draft")
            submitted = (audit.get("submitted_action") or {}).get("payload")
            check(not audit.get("program_submitted") and not turn["used_fallback"], "Automatic action")
            check(not draft or review["changed"] == (draft != submitted) or
                  (review["changed"] is None and draft == submitted), "Review is inconsistent")
            before = resolve(prefix, list(state.events), seat, draft) if draft and draft != submitted else None
            after = p.branch(adapter, state, native_action(adapter, state, seat, submitted)) if submitted else None
            check(turn["outcome"] == after, "Native action or score changed")
            if draft == submitted:
                before = after
            if game == "rhs" and before and after:
                check(before["opponent_choice"] == after["opponent_choice"], "Non-simultaneous RHS target")
            u0, life0, lost0 = effects(game, before)
            u, life, lost = effects(game, after)
            detail.append(dict(game=game, item=row["item_id"], other=row["other_roles"], seat=seat, arm=row["arm_alias"],
                               turn=turn["turn_idx"], valid=bool(after), review=review["status"], changed=review["changed"],
                               draft=action_label(draft), submitted=action_label(submitted), value_before=u0, value_after=u,
                               life_delta_before=life0, life_delta_after=life, critical_before=lost0, critical_after=lost,
                               model_calls=turn["budget"]["model_calls"], tools=turn["budget"]["tool_calls"],
                               bash=len(audit.get("bash_audit", [])), domain=len(audit.get("domain_audit", [])),
                               scheduled=sum(bool(v.get("scheduled_check")) for v in audit.get("bash_audit", [])),
                               comparison=bool(audit.get("action_comparison")), feedback=bool(audit.get("adaptation")),
                               tokens=turn["budget"]["total_tokens"]))
    return detail


def verify(name, cases):
    root = CONFIG[name]
    result = HERE.parent/name
    manifest = read(root/"frozen_manifest.json")
    check(read(root/"preview_manifest.json") == manifest, "Preflight drift")
    check(read(root/"progress.json")["state"] == "completed", "Batch incomplete")
    check(manifest["extra"]["opening_hashes"] == read(P58/"frozen_manifest.json")["extra"]["opening_hashes"],
          "Mismatched original openings")
    check(manifest["split"] == "screen" and set(manifest["extra"]["cases"]) == set(cases), "Screen only")
    cfg = manifest["extra"]["probe"]
    cap = manifest["budget"]["max_tokens_per_call"]
    if name == "p59":
        check(cfg["max_tokens"] == cap and manifest["budget"]["max_total_tokens_per_turn"] is None,
              "Mismatched config")
    entries = list(p.read_jsonl(root/"episodes.jsonl"))
    check(Counter(x["record_key"] for x in entries) == Counter(manifest["keys"]), "Missing or repeated task")
    original = {t["record_key"]: t for t in manifest["tasks"]}
    rows = []
    for e in entries:
        row = read(root/e["trace"])
        check({k: row[k] for k in e} == e and all(e[k] == v for k,v in original[e["record_key"]].items()),
              "Trace mismatch")
        rows.append(row)
    rows.sort(key=lambda r:(r["benchmark"],r["case"],ARMS.index(r["arm_alias"])))
    with ThreadPoolExecutor(max_workers=3) as pool:
        turns = [t for block in pool.map(lambda r: verify_turns(r, cases[r["case"]], cap), rows) for t in block]
    actual = {key: fixed_outcome(pr, cfg["conditions"][key]) for key,pr in cases.items()}
    records = defaultdict(list)
    ledger = list(p.read_jsonl(root/"requests.jsonl"))
    for event in ledger:
        records[event["record_key"]].append(event)
    scores, grouped = [], defaultdict(list)
    for r in rows:
        game, case, probe = r["benchmark"], r["case"], r["probe"]
        check(probe["candidate"] == cfg["conditions"][case], "Condition mismatch")
        if name == "p59":
            inp = r["turns"][0]["probe_input"]
            check(probe["requested_max_tokens"] == cap, "Probe cap changed")
            check(p._digest([inp["system"], inp["messages"]]) == probe["input_sha256"], "Probe mismatch")
        label = judgment.native_reply(game, actual[case], probe["candidate"])
        score = judgment.score_prediction(game, probe["probabilities"], label)
        check(score == probe["score"], "Probe score changed")
        events = records[r["record_key"]]
        billed = [e for e in events if e["ok"]]
        check(len(billed) == r["model_calls"] + 1, "Request count mismatch")
        for field in ("input_tokens","output_tokens","reasoning_tokens"):
            check(sum(e["usage"][field] for e in billed) == r[field] + probe["usage"][field],
                  "Token reconciliation failed")
        scores.append(dict(game=game, item=r["item_id"], arm=r["arm_alias"], other=r["other_roles"],
                           eligible=r["valid"], score=r["score"], condition=action_label(probe["candidate"]),
                           probabilities=action_label(probe["probabilities"]), observed=label, brier=score["brier"],
                           hit=score["hit"], tied=score["tied"], status=score["status"], finish=probe["finish_reason"],
                           decision_tokens=r["input_tokens"]+r["output_tokens"],
                           probe_tokens=probe["usage"]["input_tokens"]+probe["usage"]["output_tokens"],
                           total_usd=fsum(e["cost_usd"] for e in events), elapsed_s=r["elapsed_s"]))
        grouped[game, r["arm_alias"]].append(score)
    summary = [dict(game=g,arm=a,**judgment.summarize(s)) for (g,a),s in grouped.items()]
    write(result/"decisions.csv",turns)
    write(result/"predictions.csv",scores)
    write(result/"summary.csv",summary)
    print(name, "valid", sum(t["valid"] for t in turns), "/", len(turns), "requests", len(ledger),
          "decision tokens", sum(t["tokens"] for t in turns), "probe tokens", sum(s["probe_tokens"] for s in scores),
          "accounted", round(fsum(s["total_usd"] for s in scores),6))
    print("review",dict(Counter(t["review"] for t in turns)), "changed",sum(bool(t["changed"]) for t in turns),
          "probes",dict(Counter(s["status"] for s in scores)))
    for s in scores:
        print(s["item"],s["arm"],s["score"],s["observed"],s["brier"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", nargs="+", choices=tuple(CONFIG))
    selected = parser.parse_args().batches
    histories = load_cases()
    for batch in selected:
        verify(batch, histories)
