"""Verify the paired traces, ledger and conditional feedback. Never execute the saved programs."""
import argparse
from collections import defaultdict
import json
import math

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41 import analyze, verify
from .run import HERE, ROOT, ORDER, OLD, NEW, base, check, folder, p, read, reference, sha, window


def comparison(t, record, expected, seat):
    a = t["audit"]
    choice = a.get("action_comparison")
    items = a.get("bash_audit", [])
    valid = [e for e in items if "comparison" in e]
    marks = [e for e in valid if e.get("comparison_committed") is not None]
    check((a.get("comparison_feedback") or {}) == expected, "feedback not from prior revealed response")
    if record["arm"] == OLD:
        check(not valid and "action_comparison" not in a, "arm contamination")
    rows, feedback = [], {}
    for e in valid:
        table = e["comparison"]
        check(e["seat"] == seat and table["cursor"] == record["turn"] - 1 and
              table["benchmark"] == record["game"] and e["round"] == record["decision"], "response timing")
        for i, row in enumerate(table["rows"]):
            data = row["responses"]
            check(math.isclose(sum(p for _, p, _ in data), 1, abs_tol=1e-8) and
                  math.isclose(sum(p * v for _, p, v in data), row["expected"], rel_tol=1e-7, abs_tol=1e-7)
                  and row["low"] == min(x[2] for x in data) and row["high"] == max(x[2] for x in data), "mean/range")
            chosen = e.get("comparison_committed") == i
            target = record["target"] if chosen and not row["terminal"] else None
            probability = None
            if chosen:
                check(a["submitted_action"]["payload"] == row["action"] and e["result_delivered"],
                      "unchosen branch was scored")
            if target is not None:
                probability = next((p for k, p, _ in data if k == target), 0)
                feedback = dict(turn=e["round"], version=table["version"], action=row["action"],
                                observed=target, probability=probability)
            rows.append(dict(case=record["case"], arm=record["arm"], turn=record["turn"], call=e["call"],
                             delivered=int(e["result_delivered"]), automatic=int(bool(e.get("scheduled_check"))),
                             selected=int(chosen), observed=target, probability=probability,
                             action=json.dumps(row["action"], sort_keys=True),
                             scenarios=json.dumps(data), expected=row["expected"], low=row["low"], high=row["high"]))
    if choice:
        final, = [e for e in valid if e["call"] == choice["call"]]
        table = final["comparison"]
        check(choice["version"] == table["version"] == t["files"]["compare.py"]["sha256"]
              and final["result_delivered"] and len(table["rows"]) == choice["count"], "unverified program")
        match = next((i for i, row in enumerate(table["rows"]) if a["submitted_action"] and
                      a["submitted_action"]["payload"] == row["action"]), None)
        check(match == choice["selected"] == final.get("comparison_committed"), "action mismatch")
    check(len(marks) == int(bool(choice and choice["selected"] is not None)), "more than one resolved action")
    record.update(comparisons=len(valid), rejected=sum("comparison_paused" in e for e in items),
                  conditional=(choice or {}).get("varies_by_action"), matched=int(bool(marks)),
                  resolved_response=feedback.get("observed"), assigned_probability=feedback.get("probability"),
                  comparison_feedback=int(bool(expected)),
                  auto_tables=sum(bool(e.get("scheduled_check")) for e in valid))
    return rows, feedback


def verify_case(name):
    root = folder(name)
    manifest = read(root / "frozen_manifest.json")
    progress = read(root / "progress.json")
    usage = progress["usage"]
    check(manifest == read(root / "preview_manifest.json") and progress["state"] == "completed", "incomplete")
    check(not progress["retries"] and not usage["failed_requests"], "retain retries for separate analysis")
    check(manifest["extra"]["reference_sha256"] == sha(reference(name) / "frozen_manifest.json"), "control drift")
    check(tuple(manifest["extra"]["order"]) == ORDER[name] and manifest["extra"]["steps"] == 2, "wrong plan")
    label = window.CASES[name]
    prefix = p.load_prefix(label, ROOT / "runs", manifest["upstream"], prior_views=True)
    check(prefix.metadata() == manifest["extra"]["cases"][label], "history drift")
    episodes = p.read_jsonl(root / "episodes.jsonl")
    tasks = {item["record_key"]: item for item in manifest["tasks"]}
    calls = defaultdict(list)
    ids = set()
    for q in p.read_jsonl(root / "requests.jsonl"):
        check(q["request_id"] not in ids and q["model"] == manifest["model"], "physical request")
        ids.add(q["request_id"])
        calls[q["record_key"], q["turn_idx"]].append(q)
    check(len(ids) == usage["requests"] <= base.MAX_REQUESTS, "calls")
    decisions, windows, tables, verified = [], [], [], []
    for episode in episodes:
        key = episode["record_key"]
        check(all(episode[k] == v for k, v in tasks.pop(key).items()), "task")
        verified.append(verify.resolve(root, episode, manifest, prefix))
        trace = read(root / episode["trace"])
        prev, expected, block = None, {}, []
        for t in trace["turns"]:
            requests = calls.pop((key, t["turn_idx"]))
            check(all(r["requested_max_tokens"] == manifest["budget"]["max_tokens_per_call"]
                      for r in t["call_records"]), "per request cap")
            record = analyze.record(name, trace, t, prev, requests)
            rows, expected = comparison(t, record, expected, episode["evaluated_seat"])
            tables.extend(rows)
            block.append(record)
            prev = t
        w = analyze.window(block, trace["elapsed_s"])
        check(all(w[k] == trace[k] for k in ("decisions", "input_tokens", "output_tokens",
                                              "reasoning_tokens", "model_calls", "tool_calls")), "trace totals")
        for k in ("comparisons", "rejected", "matched", "comparison_feedback", "auto_tables"):
            w[k] = sum(r[k] for r in block)
        decisions.extend(block)
        windows.append(w)
    check(not tasks and not calls and tuple(w["arm"] for w in windows) == ORDER[name], "missing task or call")
    check(len({r["view"] for r in decisions if r["turn"] == prefix.visible.view.round_no}) == 1, "opening")
    totals = analyze.sum_fields(decisions)
    check(totals["model_calls"] == usage["requests"] and totals["unpriced"] == usage["unpriced_requests"]
          and totals["cached"] == usage["cached_input_tokens"] and all(totals[k] == usage[k]
          for k in ("input_tokens", "output_tokens", "reasoning_tokens")), "usage")
    evidence = {k+"_sha256": sha(root / file) for k, file in (
        ("manifest", "frozen_manifest.json"), ("requests", "requests.jsonl"), ("episodes", "episodes.jsonl"))}
    evidence.update(hashes=verify.sources(root, manifest, snapshot=True), runs=verified)
    frozen = root / "verified.json"
    if frozen.exists():
        check(evidence == read(frozen), "verified inputs changed")
    else:
        p.save_snapshot(frozen, evidence)
    dest = HERE / name
    dest.mkdir(exist_ok=True)
    csv_report(dest / "turns.csv", decisions)
    if tables:
        csv_report(dest / "comparisons.csv", tables)
    p.save_snapshot(dest / "summary.json", dict(windows=windows, total=totals, manifest=evidence["manifest_sha256"]))
    print(name, [(w["arm"], w["valid"], w.get("points", w["score"]), w["tokens"], w["comparisons"]) for w in windows])
    return windows, ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=ORDER)
    name = parser.parse_args().case
    windows, ids = [], set()
    for case in ([name] if name else ORDER):
        rows, new_ids = verify_case(case)
        check(not ids & new_ids, "duplicate request across cases")
        ids.update(new_ids)
        windows.extend(rows)
    if not name:
        fields = dict.fromkeys(k for x in windows for k in x)
        csv_report(HERE / "windows.csv", [fields | x for x in windows])
        print("Total", len(ids), "calls,", sum(x["tokens"] for x in windows), "tokens.")


if __name__ == "__main__":
    main()
