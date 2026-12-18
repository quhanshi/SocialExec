"""Offline audit for the archived 41 quote turns and 70 probes. Never execute model code."""
from ast import literal_eval
import json
import re

from measure import OUT, RUNS, read, write

SOURCE = RUNS / "flash1214_reuse_v1"
TABLE = re.compile(r"""\{\s*['"][A-H]['"]\s*:\s*[\(\[]\s*\d+[^{}]+\}""")


def quote_status(turn, command):
    match = TABLE.search(command)
    if not match:
        return "copied_rows" if command else "direct_answer"
    table = literal_eval(match[0])
    actual = {}
    for event in turn["view"]["events"]:
        name = event["speaker"]
        if event["text"] == "撤回":
            actual.pop(name, None)
        else:
            actual[name] = tuple(map(int, event["text"].split()))
    changed = sorted(n for n in set(actual) | set(table) if actual.get(n) != table.get(n))
    return "stale_" + "".join(changed) if changed else "current"


def audit():
    cases = json.loads((SOURCE / "frozen_manifest.json").read_bytes())["cases"]
    for row in sorted(read(SOURCE / "episodes.jsonl"), key=lambda r: r["record_key"]):
        case = row["scenario"]
        if int(case) < 17:
            continue
        for i, turn in enumerate(row["turns"]):
            if turn["audit"]:
                status = quote_status(cases[case][i], turn["audit"][0]["command"])
                yield dict(batch="follow", key=row["record_key"], turn=i+1, observed=status,
                           correct=turn["correct"], raw_chars="", clean_chars="")
    for batch, expected in (("diagnosis", 52), ("split", 18)):
        path = RUNS / f"flash1214_{batch}_v1"
        tasks = json.loads((path / "frozen_manifest.json").read_bytes())["tasks"]
        keys = {t["record_key"] for t in tasks}
        rows, requests = read(path / "episodes.jsonl"), read(path / "requests.jsonl")
        if not (len(rows) == len(requests) == len(keys) == expected and all(r["ok"] for r in requests)
                and keys == {r["record_key"] for r in rows} == {r["record_key"] for r in requests}):
            raise ValueError("Unexpected diagnostic run contents")
        for r in sorted(rows, key=lambda rec: rec["record_key"]):
            case = r["record_key"][:2]
            command = "\n".join(r.get("commands", []))
            if batch == "split":
                status = "regex" if "re.match(" in command else "split" if ".split()" in command else "other"
            elif "raw_chars" in r:
                status = "dsml_removed" if r["contains_dsml"] and r["has_invoke"] and not r["clean_chars"] else "text"
            elif case in ("17", "19"):
                status = quote_status(cases[case][1], command)
            elif case == "14":
                if command.startswith("cd /work/private"):
                    status = "cd_private"
                elif "/work/solve.py" in command or command.startswith("cd /work && cat > solve.py"):
                    status = "write_work_root"
                else:
                    status = "other"
            else:
                status = "regex" if "re.match(" in command else "inspection"
            yield dict(batch=batch, key=r["record_key"], turn=3 if case == "15" else 2,
                       observed=status, correct=r.get("correct", ""), raw_chars=r.get("raw_chars", ""),
                       clean_chars=r.get("clean_chars", ""))


if __name__ == "__main__":
    write(OUT / "diagnosis.csv", list(audit()))
