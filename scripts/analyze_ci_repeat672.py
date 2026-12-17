"""Offline paired analysis of public-message labels. Use --export to rebuild from local runs."""
import argparse
from collections import Counter, defaultdict
import csv
from math import sqrt
from statistics import mean, variance

from analyze_first_message190 import REPORTS, paired

ARMS = ("skill", "think_first", "notes", "exec")
TABLE = REPORTS / "CI_repeat672.csv"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def export():
    from rate_ci_repeat672 import fm, inputs, RATINGS, LOW_RATINGS
    tasks, rows = inputs()
    def checked(directory):
        ratings = [r for r in fm.read_jsonl(directory / "episodes.jsonl") if not r.get("error")]
        by_key = {r["record_key"]: r for r in ratings}
        assert len(rows) == len(by_key) == len(ratings) == 840
        for task in tasks:
            rating = by_key[task.record_key]
            assert all(rating[k] == v for k, v in task.metadata().items()) and rating["label"] in task.labels
        return by_key
    first, second = checked(RATINGS), checked(LOW_RATINGS)
    original = {(r["scenario"], int(r["seed"]), r["arm"]): r
                for file in ("CI_followup126.csv", "CI_think42.csv") for r in read(REPORTS / file)}
    out = []
    for t in tasks:
        result = first[t.record_key]
        r = rows[t.record_key]
        item = {k: r[k] for k in ("scenario", "seed", "arm")}
        sample = r.get("sample", 1)
        old = original[tuple(item.values())]
        assert r["history_sha256"] == old["history_sha256"] and r["input_sha256"] == old["input_sha256"]
        if sample == 1:
            assert old["message_sha256"] == t.message_sha256
        events = r["tool_events"]
        route = ("direct" if not events else "empty_only" if all(map(fm.empty_list, events))
                 else "python" if r["budget"]["python_exec_calls"] else "other")
        item.update(sample=sample, label=result["label"], low_label=second[t.record_key]["label"],
                    original=old["target"] if sample == 1 else "",
                    route=route, message_sha256=t.message_sha256)
        for k in ("model_calls", "total_tokens", "python_exec_calls"):
            item[k] = r["budget"][k]
        out.append(item)
    with TABLE.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, list(out[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(out, key=lambda r: tuple(r[k] for k in ("scenario", "seed", "sample", "arm"))))


def analyze(rows, samples):
    groups = defaultdict(list)
    history = defaultdict(list)
    print("Samples", samples)
    for r in rows:
        if int(r["sample"]) in samples:
            hit = int(r["label"] == "asks_specific")
            groups[r["arm"], r["scenario"]].append(hit)
            history[r["arm"], r["scenario"], r["seed"]].append(hit)
    scenes = sorted({s for _, s in groups})
    assert len(history) == 42 * 4 and len(scenes) == 16
    assert all(len(v) == len(samples) for v in history.values())
    scale = 6 * len(samples)
    rates = {}
    for a in ARMS:
        sub = [r for r in rows if r["arm"] == a and int(r["sample"]) in samples]
        rates[a] = [sum(groups[a, s]) * (scale // len(groups[a, s])) for s in scenes]
        counts = [sum(r["label"] == "asks_specific" for r in sub if int(r["sample"]) == i) for i in samples]
        flips = sum(min(v) != max(v) for (arm, _, _), v in history.items() if arm == a)
        print(a, counts, sum(counts), round(100 * mean(rates[a]) / scale, 2), "variable", flips,
              "calls/tokens/python", *(sum(int(r[k]) for r in sub)
                                       for k in ("model_calls", "total_tokens", "python_exec_calls")))
        if len(samples) == 1:
            print("original vs rubric", Counter((r["original"], int(r["label"] == "asks_specific")) for r in sub))
        elif a in ("notes", "exec"):
            print(Counter((r["route"], int(r["label"] == "asks_specific")) for r in sub))
    for a, b in (("exec", "notes"), ("exec", "skill"), ("exec", "think_first"),
                 ("notes", "skill"), ("notes", "think_first"), ("think_first", "skill")):
        d = [x-y for x, y in zip(rates[a], rates[b])]
        print(a, "-", b, paired(d, scale), [sum(x > 0 for x in d), d.count(0), sum(x < 0 for x in d)])
        if len(samples) == 4:
            # Conditional on these exact histories, assuming independent draws per arm.
            se = sqrt(sum(variance(v) / len(v) / (len(scenes) * (len(groups[arm, s]) / len(v))) ** 2
                          for (arm, s, _), v in history.items() if arm in (a, b)))
            omit = [(sum(d) - x) * 100 / ((len(scenes) - 1) * scale) for x in d]
            print("fixed-history SE", round(100 * se, 2), "leave-one-out", round(min(omit), 2), round(max(omit), 2))
    if len(samples) == 4:
        for s in scenes:
            print(s, len(groups["exec", s]), *(sum(groups[a, s]) for a in ARMS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    if parser.parse_args().export:
        export()
    data = read(TABLE)
    assert len(data) == len({tuple(r[k] for k in ("scenario", "seed", "arm", "sample")) for r in data}) == 840
    for batch in ([1], [2, 3, 4, 5], [1, 2, 3, 4, 5]):
        analyze(data, batch)
    print("Sensitivity to rating mode")
    print("First vs low", Counter((r["sample"] == "1", r["label"] == "asks_specific",
                                   r["low_label"] == "asks_specific") for r in data))
    low = [dict(r, label=r["low_label"]) for r in data]
    analyze(low, [1])
    analyze(low, [2, 3, 4, 5])
    print("Both ratings require a specific request")
    both = [dict(r, label=r["label"] if r["low_label"] == "asks_specific" else "other") for r in data]
    analyze(both, [2, 3, 4, 5])
