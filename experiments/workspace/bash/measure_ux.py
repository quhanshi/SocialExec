"""Recheck workspace traces from frozen local runs. Never execute model-written commands."""
from ast import literal_eval
from collections import Counter
from hashlib import sha256
import json
import re

from measure import BATCHES, OUT, RUNS, TOKEN_FIELDS, audit, completed_records, write
from socialrsi.workspace.shell import input_files


def copied_costs(command, prices):
    """Detect an exact inline A-first dictionary, not every form of manual copying."""
    for match in re.finditer(r"""\{\s*['"]A['"]\s*:\s*\d+\s*,[^{}]+\}""", command):
        try:
            if literal_eval(match[0]) == prices:
                return True
        except (ValueError, SyntaxError):
            pass
    return False


def inspect(directory, batch, *, roster_only=False):
    cases = json.loads((directory / "frozen_manifest.json").read_bytes())["cases"]
    stats = {r["key"]: r for r in audit(directory, batch)}
    counts = Counter()
    keys = set()
    for row in completed_records(directory)[0]:
        key = row["record_key"]
        specs = cases[row["scenario"]]
        roster = "每人费用固定为 " in specs[0]["prompt"]
        if roster_only and (not roster or row["arm"] == "A"):
            continue
        keys.add(key)
        prices = json.loads(specs[0]["prompt"].splitlines()[0].split("固定为 ")[1]) if roster else None
        for name in ("episodes", "passed", "decisions", "correct", *TOKEN_FIELDS, "bash_calls", "nonzero"):
            counts[name] += stats[key].get(name, 0)
        for spec, turn in zip(specs, row["turns"], strict=True):
            if "task" in spec["view"]:
                hashes = {n: sha256(data).hexdigest() for n, data in input_files(**spec["view"]).items()}
                if any(a["input_sha256"] != hashes for a in turn["audit"]):
                    raise ValueError(f"Changed workspace input in {key}")
            copies = 0
            for action, event in zip(turn["audit"], turn["events"], strict=True):
                copies += int(roster and copied_costs(action["command"], prices))
                counts["index_errors"] += "IndexError:" in action["stderr"]
                counts["previews"] += "Preview." in event["output"]
                counts["warnings"] += bool(action["warning"])
            counts["roster_bash_turns"] += int(roster and bool(turn["audit"]))
            counts["copy_turns"] += bool(copies)
            counts["copy_calls"] += copies
    return keys, counts


def main():
    rows = []
    matched = None
    for version in ("v3", "v4"):
        for scope in ("all", "roster_tools"):
            totals = Counter()
            keys = set()
            for batch, prefix in BATCHES.items():
                ids, counts = inspect(RUNS / (prefix[:-2] + version), batch, roster_only=scope == "roster_tools")
                totals.update(counts)
                keys.update(ids)
            if scope == "roster_tools":
                if matched is not None and matched != keys:
                    raise ValueError("Unpaired roster cases")
                matched = keys
            rows.append(dict(version=version, scope=scope, **totals))
    directory = RUNS / "flash1214_roster_v5"
    if directory.exists():
        keys, counts = inspect(directory, "roster", roster_only=True)
        if keys != matched:
            raise ValueError("Unpaired roster rerun")
        rows.append(dict(version="v5", scope="roster_tools", **counts))
    write(OUT / "v4" / "ux.csv", rows)


if __name__ == "__main__":
    main()
