"""Offline, paired, intent-to-treat analysis of completed Flash shell batches."""
from collections import Counter
from ast import literal_eval
from itertools import combinations
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "runs/workspace_bash"
OUT = ROOT / "docs/reports/workspace_bash_1214"
BATCHES = {"main": "flash1214_v1", "follow": "flash1214_reuse_v1"}
TOKEN_FIELDS = ("input_tokens", "output_tokens", "reasoning_tokens")


def read(path):
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def metrics(row):
    counts = Counter(episodes=1, passed=int(row["passed"]))
    prior = {}
    for turn in row["turns"]:
        if turn["answer"] is None:
            counts["format_errors"] += 1
        counts["decisions"] += 1
        counts["correct"] += int(turn["correct"])
        for field in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens",
                      "budget_rejections", "model_calls", "step_limit_fallback"):
            counts[field] += turn["budget"][field]
        counts["bash_turns"] += bool(turn["audit"])
        counts["bash_calls"] += len(turn["audit"])
        counts["tool_requests"] += len(turn["events"])
        for action in turn["audit"]:
            command = action["command"]
            counts["nonzero"] += int(action["exit_code"] != 0)
            counts["timeouts"] += action["timed_out"]
            counts["command_chars"] += len(command)
            counts["tmp_calls"] += int("/tmp/" in command)
            counts["log_mentions"] += int("_runs/" in command)
            # Text indicators are not proof the model used the result.
            counts["w_mentions"] += bool(re.search(r"\b(?:from\s+w\s+import|import\s+w\b)", command))
            counts["events_mentions"] += int("events.jsonl" in command)
            for name, content in prior.items():
                if name not in action["changed"] and name not in action["deleted"] and re.search(
                    r"\b(?:python3?|bash|sh)\s+(?:\./)?" + re.escape(name) + r"(?=\s|$|[;&|])", command
                ) and action["exit_code"] == 0:
                    counts["rerun_calls"] += 1
                if name in action["changed"] or name in action["deleted"]:
                    prior[name] = None
            prior = {name: value for name, value in prior.items() if value is not None}
        prior = {n: v for n, v in turn["files"].items() if n.endswith((".py", ".sh"))}
        if prior:
            counts["saved_script_turns"] += 1
    for label, source in (("bash_episodes", "bash_calls"), ("saved_episodes", "saved_script_turns"),
                          ("rerun_episodes", "rerun_calls"), ("w_episodes", "w_mentions"),
                          ("events_episodes", "events_mentions"), ("error_episodes", "nonzero")):
        counts[label] = int(counts[source] > 0)
    return counts


def completed_records(directory):
    """Only separate interrupted attempts with a verified replacement and a distinct journal scope."""
    episodes = read(directory / "episodes.jsonl")
    requests = read(directory / "requests.jsonl")
    data = [r for r in episodes if not r.get("error")]
    completed = {r["record_key"] for r in data}
    interrupted = Counter()
    for r in episodes:
        if r.get("error"):
            if r["record_key"] not in completed or "StreamInterruptedError" not in str(r["error"]):
                raise ValueError("Unresolved or unexpected episode error")
            interrupted[r["record_key"]] += 1
    exclude = {(r["record_key"], r["attempt_id"]) for r in requests if not r["ok"]}
    if Counter(key for key, _ in exclude) != interrupted:
        raise ValueError("Unmatched failed attempts")
    finished, unused = [], []
    for req in requests:
        target = unused if (req["record_key"], req["attempt_id"]) in exclude else finished
        target.append(req)
    return data, finished, unused


def audit(directory, batch):
    manifest = json.loads((directory/"frozen_manifest.json").read_bytes())
    progress = json.loads((directory/"progress.json").read_bytes())
    if progress["state"] != "completed":
        raise ValueError("Incomplete run")
    keys = {f"{t['scenario']}-{t['arm']}-{t['repeat']}" for t in manifest["tasks"]}
    data, requests, _ = completed_records(directory)
    if (len(data) != len(keys) or {r["record_key"] for r in data} != keys
            or {r["record_key"] for r in requests} != keys):
        raise ValueError("Unexpected, duplicate or missing episodes")
    journal = Counter()
    for req in requests:
        if not req["ok"] or req["model"] != manifest["model"]:
            raise ValueError("Check API failures or model changes before reporting")
        for k in TOKEN_FIELDS:
            journal[req["record_key"], k] += req["usage"][k]
        journal[req["record_key"], "model_calls"] += 1
    rows = []
    for r in sorted(data, key=lambda x:x["record_key"]):
        case = r["scenario"]
        frozen = manifest["cases"][case]
        if (len(frozen) != len(r["turns"]) or r["passed"] != all(t["correct"] for t in r["turns"])
                or r["record_key"] != f"{case}-{r['arm']}-{r['repeat']}"):
            raise ValueError(r["record_key"])
        for i, (spec, turn) in enumerate(zip(frozen, r["turns"]), 1):
            budget = turn["budget"]
            if (budget["total_tokens"] != budget["input_tokens"] + budget["output_tokens"]
                    or not 0 <= budget["reasoning_tokens"] <= budget["output_tokens"]
                    or len(turn["calls"]) != budget["model_calls"]
                    or any(sum(call[k] for call in turn["calls"]) != budget[k] for k in TOKEN_FIELDS)):
                raise ValueError("Turn usage mismatch")
            if turn["turn"] != i or spec["expected"] != turn["expected"]:
                raise ValueError("Mismatched scoring key")
            answer, expected = turn["answer"], spec["expected"]
            unordered = case == "04" or int(case) >= 9
            correct = answer is not None and (sorted(answer) == sorted(expected) if unordered else answer == expected)
            if correct != turn["correct"]:
                raise ValueError("Mismatched decision score")
            if turn["audit"]:
                rows_bytes = b"".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
                                      for e in spec["view"]["events"])
                if any(a["input_sha256"]["events.jsonl"] != sha256(rows_bytes).hexdigest() for a in turn["audit"]):
                    raise ValueError("Tool input does not match frozen visible records")
        counts = metrics(r)
        for k in (*TOKEN_FIELDS, "model_calls"):
            if journal[r["record_key"], k] != counts[k] or r.get(k, counts[k]) != counts[k]:
                raise ValueError("Journal mismatch")
        rows.append(dict(batch=batch, key=r["record_key"], case=case, arm=r["arm"], repeat=r["repeat"], **counts))
    return rows


def quote_checks(directory):
    """Post hoc check for the two literal quote tables in the archived run. Never run guest code."""
    def best(table):
        return min((sum(table[i][2] for i in team), "".join(team))
                   for team in combinations(sorted(table), 3)
                   if sum(table[i][0] for i in team) >= 76 and sum(table[i][1] for i in team) >= 20)

    cases = json.loads((directory / "frozen_manifest.json").read_bytes())["cases"]
    records = {r["record_key"]: r for r in read(directory / "episodes.jsonl")}
    for key in ("17-E-1", "19-D-1"):
        row = records[key]
        turn = row["turns"][1]
        lines = turn["audit"][0]["command"].splitlines()
        table = literal_eval(next(line[2:] for line in lines if line.startswith("d=")))
        before, chosen = best(table)
        if chosen != "".join(sorted(turn["answer"])):
            raise ValueError("Quote calculation does not reproduce the submitted answer")
        events = cases[row["scenario"]][1]["view"]["events"]
        for name, old in table.items():
            history = [e for e in events if e["speaker"] == name]
            latest = history[-1]
            new = tuple(map(int, latest["text"].split()))
            if old == new:
                continue
            source = next(e for e in reversed(history) if e["text"] == " ".join(map(str, old)))
            after, revised = best({**table, name: new})
            yield dict(key=key, turn=2, company=name, old_id=source["id"], new_id=latest["id"],
                       old_quote=source["text"], new_quote=latest["text"], chosen=chosen, old_total=before,
                       revised=revised, new_total=after, corrected=revised == "".join(sorted(turn["expected"])))


def write(path, rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, keys, restval=0)
        writer.writeheader()
        writer.writerows(rows)


def prices(group, baseline):
    """Input-token equivalents. Reasoning is already part of output."""
    result = {}
    for ratio in (4, 5):
        cost = group["input_tokens"] + ratio * group["output_tokens"]
        ref = baseline["input_tokens"] + ratio * baseline["output_tokens"]
        result[f"units_{ratio}x"] = cost
        result[f"delta_pct_{ratio}x"] = round((cost / ref - 1) * 100, 2) if ref else ""
        result[f"units_per_pass_{ratio}x"] = round(cost / group["passed"], 2) if group["passed"] else ""
    return result


def paired_summary(rows):
    """Compare only shared A/B/C instances; guided D/E exist in the follow-up only."""
    groups = {}
    keys = None
    for arm in "ABC":
        subset = [r for r in rows if r["arm"] == arm]
        here = {(r["batch"], r["case"], r["repeat"]) for r in subset}
        if not here or len(here) != len(subset) or (keys is not None and keys != here):
            raise ValueError("Unpaired comparison")
        keys = here
        counts = Counter()
        for row in subset:
            counts.update({k: v for k, v in row.items() if k != "repeat" and type(v) is int})
        groups[arm] = counts
    return [dict(arm=arm, **s, **prices(s, groups["A"])) for arm, s in groups.items()]


def previous_replay(action):
    command = action["command"]
    # A pipe to tail can mask a traceback. Writing a new file into the log slot is not reuse.
    if action["exit_code"] or "Traceback (most recent call last)" in (action.get("stdout", "") + action.get("stderr", "")):
        return False
    if re.search(r">\s*(?:/work/|\./)?_runs/previous\.sh", command):
        return False
    return bool(re.search(r"(?:^|[;&|\n])\s*(?:bash|sh)\s+(?:/work/|\./)?_runs/previous\.sh(?:\s|$|[;&|])", command))


def turn_stats(r, turn):
    diagnostics = turn["calls"][-1].get("text_diagnostics", {})
    replay = any(previous_replay(action) for action in turn["audit"])
    return dict(key=r["record_key"], arm=r["arm"], turn=turn["turn"], correct=int(turn["correct"]),
                **{k: turn["budget"][k] for k in TOKEN_FIELDS},
                non_reasoning_output=turn["budget"]["output_tokens"] - turn["budget"]["reasoning_tokens"],
                model_calls=len(turn["calls"]), bash_calls=len(turn["audit"]),
                previous_replay=int(replay), fallback=int(turn["budget"]["step_limit_fallback"]),
                empty_public=int(not turn["public"].strip()), final_dsml=int(diagnostics.get("contains_dsml", False)),
                final_raw_chars=diagnostics.get("raw_chars", ""), final_clean_chars=diagnostics.get("clean_chars", ""))


def main(version="v4"):
    rows, summary, turns, overhead = [], [], [], []
    out = OUT if version == "v1" else OUT / version
    for batch, name in BATCHES.items():
        directory = RUNS / (name.removesuffix("v1") + version)
        data = audit(directory, batch)
        if version != "v1":
            by_key = {row["key"]: row for row in data}
            completed, _, interrupted = completed_records(directory)
            for req in interrupted:
                overhead.append(dict(batch=batch, key=req["record_key"], ok=req["ok"],
                                     **{k: req["usage"][k] for k in TOKEN_FIELDS}))
            for r in sorted(completed, key=lambda x: x["record_key"]):
                per_turn = [dict(batch=batch, **turn_stats(r, t)) for t in r["turns"]]
                turns.extend(per_turn)
                row = by_key[r["record_key"]]
                for field in ("non_reasoning_output", "previous_replay", "empty_public", "final_dsml"):
                    row[field] = sum(t[field] for t in per_turn)
                row["reuse_episodes"] = int(bool(row["rerun_episodes"] or row["previous_replay"]))
        rows.extend(data)
        for arm in sorted({r["arm"] for r in data}):
            sums = Counter()
            for row in data:
                if row["arm"] == arm:
                    sums.update({k: v for k, v in row.items() if k != "repeat" and type(v) is int})
            if arm == "A":
                baseline = sums
            extra = prices(sums, baseline) if version != "v1" else {}
            summary.append(dict(batch=batch, arm=arm, **sums, **extra))
            print(batch, arm, {k: sums[k] for k in ("passed", "episodes", *TOKEN_FIELDS)}, extra)
    out.mkdir(exist_ok=True, parents=True)
    write(out / "episodes.csv", rows)
    write(out / "summary.csv", summary)
    if turns:
        write(out / "turns.csv", turns)
        write(out / "paired.csv", paired_summary(rows))
    if overhead:
        write(out / "interrupted.csv", overhead)
        print("Additional interrupted attempt requests (blanks are unknown)", len(overhead))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", choices=("v1", "v2", "v3", "v4", "v5"))
    parser.add_argument("--quote-checks", action="store_true", help="Reproduce archived second-turn quote errors")
    args = parser.parse_args()
    if args.quote_checks and args.version not in (None, "v1"):
        parser.error("The archived quote checks apply to v1 only")
    main(args.version or ("v1" if args.quote_checks else "v4"))
    if args.quote_checks:
        write(OUT / "quote_checks.csv", list(quote_checks(RUNS / BATCHES["follow"])))
