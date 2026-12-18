"""Final journal totals, NCP sampling frame and same-context checks. No paid calls."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from measure_social import OUT, TOKENS, read, check, write, run


def schedule():
    yield "smoke", "smoke_", 3
    yield "play", "", 701
    yield "prefix", "prefix_", 159
    for s in range(1, 4):
        yield "play", f"repeat{s}_", 226
    for s, n in enumerate((89, 87, 84, 82)):
        yield "review", f"feedback{s}_", n
        yield "review", f"direct{s}_", n
        yield "play", f"long{s}_", 106
        yield "play", f"notice{s}_", 147 if not s else 113
    yield "play", "avalon_follow_", 1440
    yield "review", "typed_", 130
    yield "revote", "revote_", 424
    yield "prefix", "confirm_prefix_", 212
    yield "play", "confirm_long_", 424
    yield "review", "confirm_typed_", 152
    yield "play", "confirm_notice_", 240


def usage(category, name, expected):
    p = run.RUNS / f"social_1214_{name}v1"
    progress = json.loads((p/"progress.json").read_bytes())
    check(progress["state"] == "completed" and progress["completed"] == progress["total"] == expected,
          "Unfinished batch " + p.name)
    entries = [r for r in read(p/"episodes.jsonl") if not r.get("error")]
    check(len(entries) == len({r["record_key"] for r in entries}) == expected, "Missing items")
    requests = Counter()
    for r in read(p/"requests.jsonl"):
        requests["requests"] += 1
        requests["successful_requests"] += r["ok"]
        requests.update({k:r["usage"].get(k) or 0 for k in TOKENS})
    check(all(requests[k] == progress["usage"][k] for k in ("requests", "successful_requests", *TOKENS)),
          "Journal mismatch " + p.name)
    extra = {k:requests[k]-sum(r[k] for r in entries) for k in TOKENS}
    check(all(n >= 0 for n in extra.values()), "Missing usage")
    errors = p/"attempt_errors.jsonl"
    failed_attempts = sum(1 for _ in read(errors)) if errors.exists() else 0
    return dict(category=category, directory=p.name, records=expected, **requests,
                **{"extra_"+k:v for k, v in extra.items()}, failed_attempts=failed_attempts,
                retries_last_session=progress["retries"],
                rate_limits=progress["rate_limits"], errors=progress["errors"])


def structures():
    tasks = run.nc.load_ncp_tasks()
    chosen, shapes, seen = run.sample(tasks, 7)
    by_shape = defaultdict(list)
    for t in tasks:
        if t.split == "holdout":
            by_shape[shapes[t.goal_id]].append(t)
    check(len(by_shape) == len(chosen) == 34 and not set(by_shape).intersection(seen), "Shapes")
    manifest = json.loads((run.RUNS/"social_1214_v1"/"frozen_manifest.json").read_bytes())
    rows = []
    for t in chosen:
        s = shapes[t.goal_id]
        group = by_shape[s]
        check(manifest["pairs"][t.goal_id]["shape"] == s, "Sample changed")
        check(len(group) == len({r.context_name for r in group}) == 5, "Unbalanced contexts")
        rows.append(dict(shape=s, chosen=t.goal_id, context=t.context_name, order=t.belief_order,
                         composition=t.belief_composition, length=t.goal_length, size=len(group),
                         previous=int(s in seen), members=" ".join(sorted(r.goal_id for r in group))))
    return sorted(rows, key=lambda r:r["shape"])


def check_drafts():
    def contexts(name):
        with (OUT/(name+".csv")).open(encoding="utf-8-sig") as src:
            return {r["key"]:(r["context"], r["orig"]) for r in csv.DictReader(src)}
    baseline = contexts("feedback")
    check(len(baseline) == 342 and baseline == contexts("direct"), "Different drafts")
    with (OUT/"direct.csv").open(encoding="utf-8-sig") as src:
        check(all(int(r["code_reasoning_tokens"]) == 0 for r in csv.DictReader(src)), "Thinking enabled")


def main():
    check_drafts()
    write(OUT/"ncp_structures.csv", structures())
    records = [usage(*item) for item in schedule()]
    write(OUT/"accounting.csv", records)
    for category in ("play", "review", "revote", "prefix", "smoke", "all"):
        g = [r for r in records if category in ("all", r["category"])]
        print(category, {k:sum(r[k] for r in g) for k in ("records", "requests", *TOKENS, "errors", "failed_attempts")})


if __name__ == "__main__":
    main()
