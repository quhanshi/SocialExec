"""Summarize manual code annotations. --verify checks local evidence without executing guest code."""
import argparse
import ast
from collections import Counter
import csv
from hashlib import sha256
import json

from analyze_ci_first_check import phrases
from analyze_ci_first_check_transfer import RUN, TABLE
from analyze_workspace_library import TABLE as LIBRARY, records

AUDIT = TABLE.with_name("CI_code_audit.csv")


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def reference():
    pairs = {}
    for dimension, path in (("team", TABLE), ("info", LIBRARY)):
        for r in read(path):
            if dimension == "info" and r["experiment"] != "repeat":
                continue
            key = dimension, r["scenario"], r.get("seed", r.get("context"))
            group = pairs.setdefault(key, {})
            assert r["arm"] not in group
            group[r["arm"]] = r
    assert len(pairs) == 111
    return pairs


def evidence(group, cache):
    r = group["python"]
    folder = RUN.parent/r["run"] if "run" in r else RUN.parents[1]/"workspace_library"/r["run_id"]
    if folder not in cache:
        cache[folder] = {(x["scenario"], str(x["seed"])): x for x in records(folder/"episodes.jsonl")
                         if not x.get("error") and x["arm"] == "python"}
    episode = cache[folder][r["scenario"], r.get("seed", r.get("context"))]
    key = sha256(episode["record_key"].encode()).hexdigest()[:24]
    path, = (f for f in (folder/"attempts"/key).glob("*/ci_events.jsonl")
             if not (f.parent/"failure.json").exists())
    transcript = json.loads((folder/episode["transcript_path"]).read_bytes())
    first = next(m for m in transcript["messages"] if m["kind"] == "evaluated")
    calls, literals, outputs = [], set(), set()
    later = noops = 0
    for e in records(path):
        if e["kind"] != "private_chat_tool" or e["name"] != "private_run_python":
            continue
        code = e["args"].get("code") or ""
        result = json.loads(e["output"])
        if e["round"] != first["round"]:
            later += 1
            noops += code.strip() in ('print("check")', 'print("noop")')
            continue
        calls.append([code, result["ok"], result.get("stdout", "")])
        if result["ok"]:
            outputs.update(phrases(result["stdout"]))
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    literals.update(phrases(node.value))
    assert any(ok for _, ok, _ in calls)
    match = outputs & phrases(first["text"])
    return dict(first_calls=len(calls), first_success=sum(ok for _, ok, _ in calls),
                output_match=int(bool(match)), literal_match=int(bool(match & literals)),
                later_calls=later, later_noops=noops,
                evidence_sha256=sha256(json.dumps([calls, first["text"]]).encode()).hexdigest())


def main(verify):
    rows = read(AUDIT)
    pairs, cache = reference(), {}
    for row in rows:
        group = pairs.pop((row["dimension"], row["scenario"], row["seed"]))
        assert row["category"] in ("A", "B", "C", "D") and row["observation"]
        for arm in ("python", "exec", "write"):
            assert row[arm] == group[arm]["strict"]
        if row["dimension"] == "info":
            assert all(row[a+"_share"] == group[a]["first_share"] for a in ("python", "exec", "write"))
        if verify:
            for k, v in evidence(group, cache).items():
                assert row[k] == str(v), (row["scenario"], row["seed"], k)
    assert not pairs
    for dimension in ("team", "info"):
        data = [r for r in rows if r["dimension"] == dimension]
        for label in ("A", "B", "C", "D", "CD", "ABCD"):
            subset = [r for r in data if r["category"] in label]
            results = Counter(int(r["python"])-int(r["exec"]) for r in subset)
            fields = ["python", "exec", "write", "output_match", "literal_match"]
            if dimension == "info":
                fields += ["python_share", "exec_share", "write_share"]
            print(dimension, label, len(subset), "W/L/T", results[1], results[-1], results[0],
                  {k: sum(int(r[k]) for r in subset) for k in fields})
        print({k: sum(int(r[k]) for r in data) for k in ("first_calls", "first_success", "later_calls", "later_noops")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Check code, outputs and public message fingerprints")
    main(parser.parse_args().verify)
