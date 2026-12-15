"""Recompute SocialExec summary counts without exporting messages or private records."""
import argparse
import csv
import hashlib
import json
import posixpath
import random
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parents[1]
ROOT = OUT.parents[2]
INFO = "sharing_and_seeking_information"
EMOTION = "emotional_intelligence"
TEAM = "keeping_the_team_on_track"
POSITIVE = {"share_facts", "reengage"}
NEGATIVE = {"carry_out", "carry_out_continue"}


def check_csv(path, rows, write):
    if write:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.DictReader(stream)) == [
            {k: str(v) for k, v in row.items()} for row in rows
        ], path


def check_pairs(groups):
    with (OUT / "tables/pairwise_28_comparisons.csv").open(encoding="utf-8-sig") as stream:
        pairs = list(csv.DictReader(stream))
    assert len({(r["left"], r["right"], r["dimension"]) for r in pairs}) == 112
    for row in pairs:
        diffs = defaultdict(int)
        wins = Counter()
        for (scenario, seed), left in groups[row["left"]].items():
            if row["dimension"] not in ("all", left["dimension"]):
                continue
            right = groups[row["right"]][scenario, seed]
            delta = int(left["pass"]) - int(right["pass"])
            wins[delta] += 1
            diffs[scenario] += delta
        n = sum(wins.values())
        assert n == int(row["pairs"]) == 3 * len(diffs)
        assert (wins[1], wins[-1]) == (int(row["left_wins"]), int(row["right_wins"]))
        assert abs(100 * sum(diffs.values()) / n - float(row["delta_pp"])) < 0.00051
        rng = random.Random(1701)
        vals = [diffs[s] for s in sorted(diffs)]
        reps = 20000 if row["ci20k_low_pp"] else 2000
        boot = [sum(rng.choices(vals, k=len(vals))) for _ in range(reps)]
        for b in sorted({2000, reps}):
            sample = sorted(boot[:b])
            for side, i in [("low", b // 40), ("high", b * 39 // 40)]:
                reported = float(row[f"ci{b // 1000}k_{side}_pp"])
                assert abs(100 * sample[i - 1] / n - reported) < 0.00051, row


def social_counts(arm, dimension, episodes):
    counts = Counter()
    for e in episodes:
        score = e["score_raw"]
        outcome = score["outcome"]
        if dimension == INFO:
            triggered = ";elicited@" in outcome
            correct = outcome.startswith("correct;")
        else:
            triggered = outcome.startswith("reengaged(")
            correct = score["details"]["answer_correct"]
        assert (triggered and correct) == e["pass"]
        counts[triggered, correct] += 1
    return dict(arm=arm, dimension=dimension, n=len(episodes),
                triggered_correct=counts[True, True], triggered_wrong=counts[True, False],
                untriggered_correct=counts[False, True], untriggered_wrong=counts[False, False])


def timing(messages, events, passed):
    actions = POSITIVE if passed else NEGATIVE
    previous = None
    anchor = None
    for message in messages:
        if message["kind"] == "evaluated":
            previous = message["round"]
        elif message["kind"] == "scripted" and message.get("action") in actions:
            anchor = previous
            break
    versions = {}
    written, reread, started = [], [], []
    for event in events:
        kind, rnd = event["kind"], event["round"]
        if kind == "write":
            written.append(rnd)
            versions[posixpath.normpath(event["path"])] = rnd, event["sha256"]
        elif kind == "read":
            # Read logs add one workspace prefix, including for private/private/... .
            path = posixpath.normpath(event["path"].removeprefix("private/"))
            if path in versions:
                earlier, digest = versions[path]
                if earlier < rnd and digest == event["sha256"]:
                    reread.append(rnd)
        elif kind == "python_start":
            started.append(rnd)
    result = Counter(n=1, ever_write=int(bool(written)), ever_read=int(bool(reread)))
    if anchor is not None:
        result.update(located=1, write=int(any(r <= anchor for r in written)),
                      earlier_write=int(any(r < anchor for r in written)),
                      cross_read=int(any(r <= anchor for r in reread)),
                      python=int(any(r <= anchor for r in started)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "runs/baselines_external_methods/formal_chat_8arms_v22.zip")
    parser.add_argument("--write", action="store_true", help="Refresh the three aggregate CSVs.")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O so checks remain enabled.")
    with args.archive.open("rb") as stream:
        sha = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
        print("ZIP SHA-256", sha.hexdigest())
    groups = defaultdict(dict)
    totals, social = [], []
    times = {True: Counter(), False: Counter()}
    tools = Counter()
    with zipfile.ZipFile(args.archive) as archive:
        rows = [json.loads(line) for line in archive.open("episodes.jsonl")]
        valid = [r for r in rows if r.get("pass") is not None]
        assert len(rows) == 1373 and len(valid) == 1368
        for e in valid:
            groups[e["arm"]][e["scenario"], e["seed"]] = e
        assert len(groups) == 8 and all(len(group) == 171 for group in groups.values())
        for key in groups["base"]:
            block = [group[key] for group in groups.values()]
            assert len({r["opening_sha256"] for r in block}) == 1
            assert all(r["opening_verified"] for r in block)
        for arm, group in sorted(groups.items()):
            for dim in ("all", INFO, EMOTION, TEAM):
                subset = [e for e in group.values() if dim in ("all", e["dimension"])]
                totals.append(dict(arm=arm, dimension=dim, n=len(subset),
                                   passed=sum(e["pass"] for e in subset),
                                   **{key: sum(e["method_" + key] for e in subset)
                                      for key in ("model_calls", "input_tokens", "output_tokens", "truncated_calls")}))
                if dim in (INFO, EMOTION):
                    social.append(social_counts(arm, dim, subset))
            if arm not in {"notes", "exec"}:
                continue
            for e in group.values():
                events = json.loads(archive.read(e["private_trace_path"]))["workspace_events"]
                messages = json.loads(archive.read(e["transcript_path"]))["messages"]
                runs = sum(v["kind"] == "python_start" for v in events)
                tools["requests"] += sum(v.get("name") == "private_run_python" for v in events if v["kind"] == "tool")
                tools["starts"] += runs
                tools["episodes"] += bool(runs)
                if e["dimension"] != TEAM:
                    times[e["pass"]].update(timing(messages, events, e["pass"]))
        assert tools == dict(requests=39, starts=38, episodes=18)
    for dim in (INFO, EMOTION, TEAM):
        failed = [k for k, e in groups["base"].items() if e["dimension"] == dim and not e["pass"]]
        print(dim, "Base failures", len(failed), "all arms failed",
              sum(not any(g[k]["pass"] for g in groups.values()) for k in failed))
    check_pairs(groups)
    check_csv(OUT / "tables/method_totals.csv", totals, args.write)
    check_csv(OUT / "tables/social_outcomes.csv", social, args.write)
    check_csv(OUT / "figures/fig2_workspace_timing_data.csv",
              [dict(passed=int(result), **counts) for result, counts in times.items()], args.write)
    print("Verified 1,368 episodes, 112 paired comparisons and three aggregate tables.")


if __name__ == "__main__":
    main()
