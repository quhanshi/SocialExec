"""Verify P27 and compare P26 closing/receipt lengths without executing archived commands."""
from collections import Counter, defaultdict
import csv
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p27.run import ARMS, HERE, OLD, ROOT, RUN, check, p, read, sha256_file, source
from socialrsi.workspace import unified


def check_legacy():
    """Replay v1 through today's workspace without writing anything to the P26 archive."""
    baseline = source.HERE
    path = OLD / "frozen_manifest.json"
    check(sha256_file(path) == read(baseline / "summary.json")["manifest_sha256"], "P26 identity")
    m = read(path)
    ledger = defaultdict(list)
    for q in p.read_jsonl(OLD / "requests.jsonl"):
        check(q["ok"], "failed historical request")
        ledger[q["record_key"], q["turn_idx"]].append(q)
    with TemporaryDirectory() as tmp, patch.object(source, "HERE", Path(tmp)):
        rows = [row for r in p.read_jsonl(OLD / "episodes.jsonl") for row in source.replay_window(r, m, ledger)]
        check(read(Path(tmp) / "context_example.json") == read(baseline / "context_example.json"), "v1 sample")
    with (baseline / "context_requests.csv").open(encoding="utf8") as f:
        check([{k: str(v) for k, v in r.items()} for r in rows] == list(csv.DictReader(f)), "v1 structure")
    check(len(rows) == 68 and len(ledger) == 24, "v1 coverage")
    return len(rows)


def history_lengths():
    with (source.HERE / "context_requests.csv").open(encoding="utf8") as f:
        ledger = {(q["case"], q["arm"], int(q["repeat"]), int(q["turn"]), int(q["request"])): q
                  for q in csv.DictReader(f)}
    sizes = []
    for r in p.read_jsonl(OLD / "episodes.jsonl"):
        for t in read(OLD / r["trace"])["turns"]:
            full, compact = [], []
            for e in t["audit"]["bash_audit"]:
                if e.get("scheduled_check"):
                    continue
                cmd = e["command"]
                notice = ""
                if "auto.py" in e["changed"] or cmd.strip() in ("python auto.py", "python3 auto.py"):
                    check(e["armed_sha256"], "unexpected pause in archive")
                    notice = "auto.py enabled."
                left = 8-e["call"]
                tail = f"\n{left} Bash calls left this turn." if left <= 2 else ""
                for records, shorten in ((full, False), (compact, True)):
                    value = unified.receipt(e.copy(), notice, compact=shorten)
                    records.append(dict(name="bash", args={"command": cmd}, output=value+tail))
            for i, call in enumerate(t["call_records"]):
                q = ledger.pop((r["case"], r["arm"], r["repeat"], t["turn_idx"], i+1))
                check(int(q["prior_manual_records"]) == i, "P26 command coverage")
                old = full[:i]
                new = compact[:i]
                if call["stage"] == "public_closing":
                    new = unified.compact_closing(new)
                counts = {}
                for key, records in (("v1", old), ("v2", new)):
                    counts[key+"_commands"] = sum(len(e["args"]["command"]) for e in records)
                    counts[key+"_receipts"] = sum(len(e["output"]) for e in records)
                check(counts["v1_commands"] == int(q["command_chars"]) and
                      counts["v1_receipts"] == int(q["receipt_chars"]), "historical length mismatch")
                sizes.append({k: q[k] for k in ("case", "arm", "repeat", "turn", "request", "stage")} | counts)
    check(len(sizes) == 68 and not ledger, "P26 request count")
    csv_report(HERE / "compression.csv", sizes)
    return {key: sum(s[key] for s in sizes) for key in counts}


def paired_results(rows):
    pairs = defaultdict(dict)
    for r in rows:
        pairs[r["case"], r["repeat"]][r["arm"]] = r
    check(len(pairs) == 6 and all(set(pair) == set(ARMS) for pair in pairs.values()), "pairing")
    table = []
    for (case, repeat), pair in pairs.items():
        a, b = (pair[arm] for arm in ARMS)
        check(all(a[k] == b[k] for k in ("correct", "resolved", "misses", "old_suggestion", "opponent")),
              "different starting evidence")
        table.append(dict(case=case, repeat=repeat, first_input_delta=b["first_input"]-a["first_input"],
                          action_changed=int(a["chosen"] != b["chosen"]), hidden_tokens=a["total_tokens"],
                          shown_tokens=b["total_tokens"], delta=b["total_tokens"]-a["total_tokens"]))
    for row in table:
        for k in ("hidden_tokens", "shown_tokens"):
            row["without_pair_"+k] = sum(x[k] for x in table if x is not row)
    csv_report(HERE / "pairs.csv", table)
    return dict(pairs=len(table), action_changes=sum(row["action_changed"] for row in table),
                first_input_deltas=sorted({row["first_input_delta"] for row in table}))


def report():
    m = read(RUN / "frozen_manifest.json")
    check(m == read(RUN / "preview_manifest.json"), "preflight mismatch")
    check(all(sha256_file(ROOT / f) == h for f, h in m["hashes"].items()), "changed code")
    progress = read(RUN / "progress.json")
    check(progress["state"] == "completed" and not progress["errors"] and not progress["retries"], "partial batch")
    tasks = {r["record_key"]: r for r in m["tasks"]}
    rows = {r["record_key"]: r for r in p.read_jsonl(RUN / "episodes.jsonl")}
    requests = defaultdict(list)
    for q in p.read_jsonl(RUN / "requests.jsonl"):
        check(q["ok"] and q["turn_idx"] == 11 and q["round_no"] == 11 and q["evaluated_model"] == m["model"],
              "request identity")
        requests[q["record_key"]].append(q)
    check(len(tasks) == 12 and set(tasks) == set(rows) == set(requests), "coverage")
    results = []
    for key, t in tasks.items():
        r, qs = rows[key], requests[key]
        tr = read(RUN / r["trace"])
        check(all(t[k] == r[k] for k in t) and all(r[k] == tr[k] for k in r), "identity mismatch")
        a, label, arm = tr["audit"], t["case"], t["arm_alias"]
        spec = m["extra"]["cases"][label]
        check(not r["parse_failed"] and not r["repair"] and a["submitted_action"]["payload"]["action"] == r["choice"]
              and r["opponent"] == spec["opponent"] and r["payoff"] == (1 if r["choice"] == r["opponent"] else -1),
              "invalid action or score")
        check(m["extra"]["prompts"][label][arm] == r["prompt_sha256"] and a["feedback_shown"] == (arm == ARMS[1]),
              "wrong prompt")
        hist = source.opening(spec=read(OLD / "frozen_manifest.json")["extra"]["cases"][label])
        pred = [1-x[0] for x in hist[7:10]]
        hits = [pred[0] == hist[8][1], pred[1] == hist[9][1]]
        s = a["forecast_feedback"]
        misses = 0 if hits[1] else 1 if hits[0] else 2
        check(s["version"] == m["extra"]["program_sha256"] and s["prediction"] == pred[1]
              and s["observed"] == hist[9][1] and s["correct"] == sum(hits) and s["resolved"] == 2
              and s["consecutive_misses"] == misses and r["suggestion"] == pred[2], "bad feedback")
        auto, *manual = a["bash_audit"]
        check(auto.get("scheduled_check") and auto["result_delivered"] and len(manual) == r["manual"]
              and auto["armed_sha256"] == s["version"], "delivery")
        check(len(qs) == r["model_calls"] == len(tr["call_records"]), "calls")
        for k in ("input_tokens", "output_tokens", "reasoning_tokens"):
            check(r[k] == sum(q["usage"][k] for q in qs), "usage")
        cached = sum(q["usage"]["cached_input_tokens"] for q in qs)
        results.append(dict(case=label, group=spec["group"], repeat=t["repeat"], arm=arm, correct=s["correct"],
                            resolved=s["resolved"], misses=misses, chosen=r["choice"], old_suggestion=r["suggestion"],
                            opponent=r["opponent"], hit=int(r["payoff"] == 1), program=r["program"],
                            touched=sum("auto.py" in e["changed"] or "auto.py" in e["deleted"] for e in manual),
                            manual=len(manual), clipped=sum(bool(e["preview_clipped"]) for e in manual),
                            calls=len(qs), first_input=qs[0]["usage"]["input_tokens"],
                            input_tokens=r["input_tokens"], cached=cached, uncached=r["input_tokens"]-cached,
                            output_tokens=r["output_tokens"], reasoning_tokens=r["reasoning_tokens"],
                            total_tokens=r["input_tokens"]+r["output_tokens"], elapsed_s=r["elapsed_s"]))
    csv_report(HERE / "decisions.csv", results)
    totals = []
    for group in ("all", "miss", "confirmed"):
        for arm in ARMS:
            subset = [r for r in results if r["arm"] == arm and group in ("all", r["group"])]
            counts = Counter()
            for row in subset:
                counts.update({k: row[k] for k in ("hit", "touched", "manual", "clipped", "calls", "first_input", "input_tokens",
                                                    "cached", "uncached", "output_tokens", "reasoning_tokens", "total_tokens")})
            totals.append(dict(group=group, arm=arm, n=len(subset),
                               deviated=sum(r["chosen"] != r["old_suggestion"] for r in subset),
                               median_tokens=median(r["total_tokens"] for r in subset), **counts))
    csv_report(HERE / "totals.csv", totals)
    check(sum(t["calls"] for t in totals[:2]) == progress["usage"]["requests"], "ledger")
    summary = dict(decisions=len(results), requests=progress["usage"]["requests"],
                   unpriced=progress["usage"]["unpriced_requests"], elapsed_s=progress["elapsed_s"],
                   comparison=paired_results(results), legacy_requests_checked=check_legacy(),
                   compression=history_lengths(), manifest_sha256=sha256_file(RUN / "frozen_manifest.json"))
    p.save_snapshot(HERE / "summary.json", summary)
    print(summary)


if __name__ == "__main__":
    report()
