"""Offline counts for docs/research/workspace-capabilities.md. No model calls."""

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_rows(directory):
    with (directory / "episodes.jsonl").open(encoding="utf-8-sig") as f:
        records = [row for row in map(json.loads, f) if not row.get("error")]
    keys = {r["record_key"] for r in records}
    if len(keys) != len(records) or any(type(r["pass"]) is not bool for r in records):
        raise ValueError(f"Duplicate or unscored record in {directory}")
    return records


def active():
    with (ROOT / "docs/reports/SocialExec_v4_pairs.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    keys = {(r["scenario"], int(r["seed"])) for r in rows}
    assert len(keys) == len(rows) == 36
    print("U00/U01/U08 outcomes", Counter(r["U00"] + r["U01"] + r["U08"] for r in rows))
    a = {i for i, r in enumerate(rows) if r["U08"] != r["U01"]}
    b = {i for i, r in enumerate(rows) if r["U00"] == "1" and r["U01"] == "0"}
    w = {i for i, r in enumerate(rows) if int(r["U08_warning"])}
    print("U08 vs U01 disagreements, U01 losses to U00, warnings, union",
          len(a), len(b), len(w), len(a | b | w))
    print("overlaps AB, AW, BW", len(a & b), len(a & w), len(b & w))
    for group in sorted({r["purpose"] for r in rows}):
        subset = [r for r in rows if r["purpose"] == group]
        print(group, len(subset), {arm: sum(int(r[arm]) for r in subset)
                                  for arm in ("U00", "U01", "U08", "U06", "U10")})

    directory = ROOT / "runs/active_workspace/aw_chat_screen288_v4"
    if not (directory / "episodes.jsonl").exists():
        print("Skipping private turn counts (local v4 run absent)")
        return
    records = load_rows(directory)
    indexed = {(x["scenario"], x["seed"], x["arm"]): x for x in records}
    assert len(records) == len(indexed) == 288
    receipts = Counter()
    for row in rows:
        key = row["scenario"], int(row["seed"])
        for arm in ("U00", "U01", "U08", "U09", "U10", "U06", "U07", "U11"):
            assert indexed[(*key, arm)]["pass"] == int(row[arm])
        trace = directory / indexed[(*key, "U08")]["private_trace_path"]
        turns = json.loads(trace.read_text(encoding="utf-8-sig"))["active_turns"]
        warnings = 0
        for turn in turns:
            events = [e for e in turn["events"] if e["kind"] == "delivered" and not e.get("version")]
            for event in events:
                status = event["data"]["status"]
                receipts[event["phase"], status, turn["changed"]] += 1
                if status == "warning":
                    warnings += 1
                    assert turn["reviewed"] and len(events) == 1
        assert warnings == int(row["U08_warning"])
    print("delivered program receipts by phase, status, text changed", receipts)


def sandbox():
    for run, arms, n in [
        ("p17_initiative12_workspace_v2", ["mirror_notes", "exec_manual", "exec"], 36),
        ("p17_initiative7_v1", ["exec", "exec_observed"], 14),
        ("p17_initiative_extension4_v1", ["exec", "exec_observed"], 12),
    ]:
        directory = ROOT / "docs/archive/phase17/runs" / run
        if not (directory / "episodes.jsonl").exists():
            print("Skipping absent local run", run)
            continue
        records = load_rows(directory)
        for arm in arms:
            rows = [r for r in records if r["arm"] == arm]
            assert len(rows) == n
            print(run, arm, n, {k: sum(bool(r[k]) for r in rows) for k in
                               ("pass", "sync_calls", "python_calls", "published_files",
                                "native_submit_attempts", "check_calls", "check_reuses")})


def interfaces():
    for file in sorted((ROOT / "docs/archive/phase16/runs").glob("p16_*/episodes.jsonl")):
        groups = defaultdict(list)
        for r in load_rows(file.parent):
            if r["analysis_group"] != "check_cond":
                groups[r["arm"], r["reasoning_effort"]].append(r)
        # Keep models, reasoning budgets and repeat batches separate.
        for key, rows in sorted(groups.items()):
            assert len(rows) == len({(r["condition_id"], r["seed"]) for r in rows}) == 20
            print(file.parent.name, *key, "passed", sum(r["pass"] for r in rows),
                  "used Python", sum(r["workspace_stats"]["exec_count"] > 0 for r in rows))


if __name__ == "__main__":
    active()
    sandbox()
    interfaces()
