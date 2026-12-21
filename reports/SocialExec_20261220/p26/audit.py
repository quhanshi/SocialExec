"""Read P26 logs and verify program transitions. Never execute commands from model traces."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
import json

from reports.SocialExec_20261220.audit import csv_report, request_stats, verify_native
from reports.SocialExec_20261220.p26.run import ARMS, DIGEST, HERE, RUN, check, p, plan, read
from socialrsi.experiments.resources import sha256_file

COUNTS = ("wins", "payoff", "diverged", "local_rule_payoff", "scheduled", "delivered", "manual",
          "manual_auto_changes", "manual_note_changes", "other_script_changes", "auto_note_changes",
          "errors", "model_calls", "input_tokens", "cached", "uncached", "output_tokens", "reasoning_tokens",
          "total_tokens", "bash_s", "queue_s")


def touches(e, path):
    return path in e["changed"] or path in e["deleted"]


def follow_files(before, entries, after):
    scripts = before["scripts"].copy()
    ready = before["armed"]
    for e in entries:
        for path in e["deleted"]:
            scripts.pop(path, None)
        scripts.update({k: v for k, v in e["changed"].items() if k.endswith((".py", ".sh"))})
        ready = bool(e.get("armed_sha256"))
        if ready:
            check(e["armed_sha256"] == scripts.get("auto.py"), "armed version")
    check(scripts == after["scripts"] and scripts.get("auto.py") == after["auto"] and ready == after["armed"],
          "inconsistent script ledger")


def decision(t, req, expected):
    n, before, after = t["turn_idx"], t["before"], t["after"]
    entries = t["audit"]["bash_audit"]
    follow_files(before, entries, after)
    scheduled = [e for e in entries if e.get("scheduled_check")]
    manual = [e for e in entries if not e.get("scheduled_check")]
    check(len(scheduled) == int(before["armed"]) and entries == scheduled + manual, "schedule")
    check(all(e["round"] == n and e["seat"] == "seeker" for e in entries), "entry time")
    check(len(manual) == t["audit"]["bash_summary"]["bash_calls"], "manual count")
    if scheduled:
        e, = scheduled
        check(e["command"] == "python auto.py", "unexpected automatic command")
        if before["auto"] == DIGEST:
            check(e["armed_sha256"] == DIGEST and e["result_delivered"] and e["exit_code"] == 0
                  and e["stdout"].strip().endswith(f"pred_opp={expected} action={expected}"), "receipt")
    if after["auto"] and before["auto"] != after["auto"]:
        src = t["new_source"].encode()
        if len(src) < 8192:
            check(sha256(src).hexdigest() == after["auto"], "saved version")
    use = request_stats(req, [t])
    check(use["known_cache_calls"] == use["model_calls"] == t["budget"]["model_calls"], "usage coverage")
    check(all(q["turn_idx"] == q["round_no"] == n for q in req), "request turn")
    o = t["outcome"]
    check(o["payoff"] == (1 if o["choice"] == o["opponent_choice"] else -1)
          and o["choice"] == t["audit"]["submitted_action"]["payload"]["action"], "score")
    check(t["original_prediction"] == expected, "local rule")
    delivered = int(bool(scheduled and scheduled[0]["result_delivered"] and scheduled[0]["exit_code"] == 0
                         and not scheduled[0]["warning"] and scheduled[0]["stdout"].strip()))
    return dict(turn=n, choice=o["choice"], opponent=o["opponent_choice"], wins=int(o["payoff"] > 0),
                payoff=o["payoff"], original_rule=expected, diverged=int(expected != o["choice"]),
                local_rule_payoff=1 if expected == o["opponent_choice"] else -1,
                auto_before=before["auto"] or "", auto_after=after["auto"] or "", armed_after=int(after["armed"]),
                scheduled=len(scheduled), delivered=delivered, manual=len(manual),
                manual_auto_changes=sum(touches(e, "auto.py") for e in manual),
                manual_note_changes=sum(touches(e, ".notes.json") for e in manual),
                auto_note_changes=sum(touches(e, ".notes.json") for e in scheduled),
                other_script_changes=sum(any(k != "auto.py" and k.endswith((".py", ".sh"))
                                         for k in [*e["changed"], *e["deleted"]]) for e in manual),
                errors=sum(e["exit_code"] != 0 or bool(e["warning"]) for e in entries),
                bash_s=sum(e["elapsed_s"] for e in entries), queue_s=sum(e["docker_queue_wait_s"] for e in entries),
                total_tokens=use["input_tokens"]+use["output_tokens"],
                **{k: use[k] for k in ("input_tokens", "cached", "uncached", "output_tokens",
                                       "reasoning_tokens", "model_calls")})


def transition(first, second):
    if not first["manual_auto_changes"]:
        return "retained" if first["armed_after"] else "paused"
    if not first["auto_after"] and not second["scheduled"]:
        return "removed"
    if first["auto_after"] == DIGEST:
        return "restored" if first["armed_after"] else "paused"
    return "revised_delivered" if second["delivered"] else "revision_unconfirmed"


def window(task, r, turns, requests, spec):
    check(len(turns) == 2 and [t["turn_idx"] for t in turns] == [11, 12], "two decisions")
    a, b = turns
    carry = task["arm"] == "carry"
    initial = spec["private"] if carry else dict(auto=None, armed=False, notes="", scripts={})
    check(a["before"] == initial and a["after"] == b["before"], "snapshot chain")
    check(a["visible_sha256"] == spec["visible_sha256"] and
          a["outcome"]["opponent_choice"] == spec["blind"][0]["opponent_choice"], "opening mismatch")
    check(("auto.py" in a["audit"]["workspace_hint"]) == carry, "first reminder")
    if carry:
        note = json.loads(initial["notes"])
        check(note["fact"] in a["audit"]["workspace_hint"], "round 10 prediction absent")
    identity = {k: task[k] for k in ("case", "arm", "repeat")}
    identity["group"] = spec["group"]
    choices = (spec["blind"][0]["choice"], 1-a["outcome"]["choice"])
    rows = [{**identity, **decision(t, [q for q in requests if q["ok"] and q["turn_idx"] == t["turn_idx"]], pred)}
            for t, pred in zip(turns, choices, strict=True)]
    totals = {k: sum(row[k] for row in rows) for k in COUNTS}
    check(totals["payoff"] == r["window_payoff"] and totals["manual"] == r["bash_calls"]
          and totals["scheduled"] == r.get("scheduled_checks", 0), "window counts")
    check(all(totals[k] == r[k] for k in ("model_calls", "input_tokens", "output_tokens", "reasoning_tokens")),
          "window usage")
    if carry:
        status = transition(*rows)
    elif rows[0]["auto_after"]:
        check(rows[0]["manual_auto_changes"], "fresh program provenance")
        status = "created_delivered" if rows[1]["delivered"] else "creation_unconfirmed"
    else:
        status = "unseeded"
    blind = sum(o["payoff"] for o in spec["blind"])
    summary = dict(**identity, status=status, opening_win=rows[0]["wins"], last_turn_edit=rows[1]["manual_auto_changes"],
                   blind_payoff=blind, delta_blind=totals["payoff"]-blind, elapsed_s=r["elapsed_s"], **totals)
    return rows, summary


def inspect(native=False):
    m = read(RUN / "frozen_manifest.json")
    check(m == read(RUN / "preview_manifest.json"), "preview changed")
    if native:
        prefixes, _, _, current = plan()
        check(m == json.loads(json.dumps(current, default=str)), "pinned replay changed")
    specs = m["extra"]["cases"]
    tasks = {t["record_key"]: t for t in m["tasks"]}
    check(len(tasks) == 12 and set(product(specs, ARMS, (0, 1))) ==
          {(t["case"], t["arm"], t["repeat"]) for t in tasks.values()}, "coverage")
    requests = defaultdict(list)
    for req in p.read_jsonl(RUN / "requests.jsonl"):
        check(req["record_key"] in tasks and req["evaluated_model"] == m["model"], "unknown request")
        requests[req["record_key"]].append(req)
    observations, windows, checked = [], [], []
    seen, by_window = set(), set()
    for r in p.read_jsonl(RUN / "episodes.jsonl"):
        key = r["record_key"]
        check(key not in seen and key in tasks, "duplicate record")
        seen.add(key)
        check(r["trace"] == "transcripts/" + p._digest(key)[:20] + ".json", "trace path")
        trace = read(RUN / r["trace"])
        task = tasks[key]
        check(all(v == r[k] == trace[k] for k, v in task.items()), "identity")
        if r["parse_failed"]:
            continue
        rows, summary = window(task, r, trace["turns"], requests[key], specs[task["case"]])
        observations.extend(rows)
        windows.append(summary)
        by_window.add(key)
        if native:
            checked.append((prefixes[task["case"]], trace["turns"], r))
    if native:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda args: verify_native(*args), checked))
    progress = read(RUN / "progress.json")
    attempts = [q for group in requests.values() for q in group]
    stats = dict(state=progress["state"], stop_reason=progress["stop_reason"], completed=len(seen),
                 valid_windows=len(windows), decisions=len(observations), elapsed_s=progress["elapsed_s"],
                 requests=len(attempts), failed_requests=sum(not q["ok"] for q in attempts),
                 priced_requests=sum(q["cost_usd"] is not None for q in attempts),
                 retries=progress["retries"], errors=progress["errors"],
                 missing_or_invalid=[k for k in tasks if k not in by_window],
                 manifest_sha256=sha256_file(RUN / "frozen_manifest.json"))
    stats["all_requests_usage"] = {k: progress["usage"][k] for k in
                                   ("cached_input_tokens", "uncached_input_tokens", "input_tokens",
                                    "output_tokens", "reasoning_tokens")}
    stats["requests_outside_valid_windows"] = sum(q["record_key"] not in by_window for q in attempts)
    if progress["state"] == "completed":
        check(len(attempts) == progress["usage"]["requests"] and len(seen) == len(tasks), "incomplete ledger")
        for k in ("input_tokens", "output_tokens", "reasoning_tokens"):
            check(sum((q.get("usage") or {}).get(k, 0) for q in attempts) == progress["usage"][k], "tokens")
    return observations, windows, stats


def report(native=False):
    observations, windows, stats = inspect(native)
    print({k: v for k, v in stats.items() if k != "missing_or_invalid"})
    check(stats["state"] not in ("running", "draining"), "still in flight")
    order = lambda r: (r["case"], r["repeat"], r["arm"], r.get("turn", 0))
    totals, pairs = [], []
    for group, arm in product(("miss", "confirmed"), ARMS):
        subset = [w for w in windows if w["group"] == group and w["arm"] == arm]
        status = Counter(w["status"] for w in subset)
        totals.append(dict(group=group, arm=arm, windows=len(subset),
                           revised=status["revised_delivered"], removed=status["removed"],
                           retained=status["retained"], paused=status["paused"], created=status["created_delivered"],
                           **{k: sum(w[k] for w in subset) for k in
                              (*COUNTS, "opening_win", "blind_payoff", "delta_blind", "last_turn_edit")}))
    for case, rep in sorted({(r["case"], r["repeat"]) for r in windows}):
        pair = {r["arm"]: r for r in windows if r["case"] == case and r["repeat"] == rep}
        if set(pair) != set(ARMS):
            continue
        a, b = pair["carry"], pair["fresh"]
        pairs.append(dict(case=case, repeat=rep, group=a["group"], carry=a["payoff"], fresh=b["payoff"],
                          blind=a["blind_payoff"], carry_minus_fresh=a["payoff"]-b["payoff"],
                          extra_tokens=a["total_tokens"]-b["total_tokens"]))
    csv_report(HERE / "turns.csv", sorted(observations, key=order))
    csv_report(HERE / "windows.csv", sorted(windows, key=order))
    csv_report(HERE / "totals.csv", totals)
    csv_report(HERE / "pairs.csv", pairs)
    # This table does not weight the deterministic opponent by the number of LLM replicates.
    specs = read(RUN / "frozen_manifest.json")["extra"]["cases"]
    csv_report(HERE / "blind.csv", [
        dict(case=c, group=s["group"], turn=i, **o) for c, s in specs.items() for i, o in enumerate(s["blind"], 11)
    ])
    p.save_snapshot(HERE / "summary.json", stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    report(parser.parse_args().native)
