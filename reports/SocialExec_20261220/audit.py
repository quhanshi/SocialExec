"""Offline P21/P22 audit. Never run recorded model commands or contact the model."""
import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict
import json
from pathlib import Path

from socialrsi.analysis.social_tom_work import audit_turns
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT

HERE = Path(__file__).resolve().parent
RUNS = {"p21": "socialexec_unified_p21", "p22": "socialexec_rhs_p22"}
TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
WORK = (
    "bash_calls", "error_calls", "task_computation_calls", "visible_display_calls", "visible_transform_calls",
    "visible_comparison_calls", "w_helper_calls", "pool_helper_calls", "trials_file_calls",
    "script_available_turns", "verified_script_reuse_turns", "note_write_calls",
    "scheduled_checks", "check_evidence_delivered", "check_pauses", "repeated_reads_skipped",
)


def check(ok, label):
    if not ok:
        raise ValueError(label)


def verify_native(prefix, turns, row):
    seat = row["evaluated_seat"]
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        for i, turn in enumerate(turns):
            view = adapter.seat_view(state, seat)
            check(view == prefix.visible.view if not i else adapter.current_actor(state) == seat, "actor or opening")
            check(turn["turn_idx"] == prefix.visible.decision + i and turn["round_no"] == view.round_no, "timing")
            if "window_payoff" in row:
                check(turn["visible_sha256"] == p._digest(asdict(view)), "changed seat view")
            a = turn["audit"]["submitted_action"]["payload"]
            action, error, _ = adapter.parse_action(state, seat, json.dumps(a))
            check(action is not None, error)
            check(p.branch(adapter, state, action) == turn.get("outcome", row.get("outcome")), "native outcome")


def request_stats(requests, turns):
    calls = [c for t in turns for c in t["call_records"]]
    check(len(calls) == len(requests) and all(r["ok"] for r in requests), "request count or failure")
    s = Counter()
    for req, call in zip(requests, calls, strict=True):
        usage = req["usage"]
        check(all(usage[k] == call[k] for k in TOKENS), "request and transcript usage differ")
        s.update({k: usage[k] for k in TOKENS})
        cached = usage.get("cached_input_tokens")
        if cached is not None:
            check(0 <= cached <= usage["input_tokens"], "cache counts")
            s.update(known_cache_calls=1, cached=cached, uncached=usage["input_tokens"] - cached)
        else:
            s.update(unknown_cache_input=usage["input_tokens"])
        stop = call["finish_reason"]
        check(stop in ("tool_calls", "stop"), "unclassified response")
        s["tool_reply_tokens" if stop == "tool_calls" else "final_reply_tokens"] += (
            usage["output_tokens"] - usage["reasoning_tokens"])
        s.update(model_calls=1, priced_calls=int(req.get("cost_usd") is not None))
    s.update(decisions=len(turns), over_first_call=len(calls) - len(turns))
    return s


def work_stats(turns):
    s = Counter()
    written = set()
    for turn, audit in zip(turns, audit_turns(turns), strict=True):
        s.update({k: audit[k] for k in WORK})
        s.update(at_tool_limit=int(turn["budget"]["tool_calls"] == 8),
                 comparable=int(turn["audit"].get("post_exec_action_changed") is not None))
        for entry in turn["audit"].get("bash_audit", []):
            s.update(clipped=int(bool(entry["preview_clipped"])), bash_s=entry["elapsed_s"],
                     queue_s=entry["docker_queue_wait_s"])
            for path in entry["changed"]:
                if path.endswith((".py", ".sh")):
                    s["scripts_changed" if path in written else "scripts_created"] += 1
                    written.add(path)
            written.difference_update(entry["deleted"])
    return s


def csv_report(path, rows):
    fields = dict.fromkeys(k for row in rows for k in row)
    with path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.DictWriter(fp, fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(row[k], 4) if isinstance(row.get(k), float) else row.get(k, 0)
                             for k in fields})


def audit(batch, native):
    run = ROOT / "runs" / "prefix" / RUNS[batch]
    m = json.loads((run / "frozen_manifest.json").read_bytes())
    progress = json.loads((run / "progress.json").read_bytes())
    rows = list(p.read_jsonl(run / "episodes.jsonl"))
    tasks = {t["record_key"]: t for t in m["tasks"]}
    requests = defaultdict(list)
    for req in p.read_jsonl(run / "requests.jsonl"):
        requests[req["record_key"]].append(req)
    check(progress["state"] == "completed" and not any(progress[k] for k in ("errors", "retries", "pending")),
          "Only complete runs without retries are supported")
    check(len(rows) == len(tasks) == len(m["tasks"]) and set(tasks) == set(requests) == {
        r["record_key"] for r in rows}, "missing, extra or duplicate tasks")
    prefixes, records, windows, sums = {}, [], [], defaultdict(Counter)
    for r in sorted(rows, key=lambda r: (r["case"], r["arm_alias"])):
        key, label, arm = r["record_key"], r["case"], r["arm_alias"]
        check(r["trace"] == "transcripts/" + p._digest(key)[:20] + ".json", "trace path")
        trace = json.loads((run / r["trace"]).read_bytes())
        turns = trace["turns"]
        check(all(r[k] == v == trace[k] for k, v in tasks[key].items()), "trace identity")
        check(not r["parse_failed"] and not any(t["repair_attempted"] or t["error_category"] != "ok" for t in turns),
              "invalid decision")
        check(len(turns) == m["extra"].get("steps", 1), "incomplete window")
        if batch == "p22":
            check(sum(t["outcome"]["payoff"] for t in turns) == r["window_payoff"], "window sum")
            for t, w in zip(turns, audit_turns(turns), strict=True):
                windows.append(dict(case=label, arm=arm, round=t["round_no"], visible_sha256=t["visible_sha256"],
                                    choice=t["outcome"]["choice"], opponent=t["outcome"]["opponent_choice"],
                                    payoff=t["outcome"]["payoff"], model_calls=t["budget"]["model_calls"],
                                    bash=w["bash_calls"], note_write=w["note_write_calls"],
                                    reminder=w["work_reminder_turns"], script_reuse=w["verified_script_reuse_turns"],
                                    automatic=w["scheduled_checks"]))
        else:
            check(trace["outcome"] == r["outcome"], "outcome copy")
        if native:
            if label not in prefixes:
                prefixes[label] = p.load_prefix(label, ROOT / "runs", m["upstream"], prior_views=True)
                check(prefixes[label].metadata() == m["extra"]["cases"][label], "source metadata")
            verify_native(prefixes[label], turns, r)
        stats = request_stats(requests[key], turns)
        stats.update(work_stats(turns))
        check(all(r[k] == stats[k] for k in (*TOKENS, "model_calls", "bash_calls")), "episode totals")
        stats.update(elapsed_s=r["elapsed_s"])
        for k in ("cached", "uncached", "unknown_cache_input", "scripts_created", "scripts_changed"):
            stats.setdefault(k, 0)
        sums[arm].update(stats)
        records.append(dict(case=label, arm=arm, **stats))
    for label in m["extra"]["cases"]:
        check(sorted(r["arm"] for r in records if r["case"] == label) == ["A", "SocialExec"], "pair")
    csv_report(HERE / batch / "usage.csv", records)
    if windows:
        csv_report(HERE / batch / "turns.csv", windows)
    csv_report(HERE / batch / "totals.csv", [dict(arm=k, **v) for k, v in sorted(sums.items())])
    print(batch, len(rows), "records,", round(progress["elapsed_s"], 1), "s wall, native replay", native)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help="Also rebuild prefixes and verify every outcome")
    args = parser.parse_args()
    for name in RUNS:
        audit(name, args.native)
