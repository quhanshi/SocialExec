"""Trace first disclosure to the preceding evaluated post, using existing CI transcripts."""
from collections import Counter, defaultdict
from pathlib import Path
import json

from analyze_first_message190 import paired
from audit_exec_evidence import OLD, FIXED, digest, load_trace, observe, save

ARMS = ("base", "skill", "notes", "exec")


def check_python(folder, record, post):
    attempt = folder / "attempts" / Path(record["private_trace_path"]).parent.name
    log, = attempt.glob("*/ci_events.jsonl")
    # Only count calls on or before the post eliciting the disclosure.
    calls = [e for e in map(json.loads, log.read_bytes().splitlines())
             if e.get("name") == "private_run_python" and e["round"] <= post]
    assert calls
    if post == 2:
        print(record["scenario"], "stdout before second disclosure",
              Counter(json.loads(e["output"])["stdout"].strip() for e in calls))
    return len(calls)


def collect():
    groups = defaultdict(dict)
    for run in OLD + [FIXED]:
        fixed = run == FIXED
        folder = (Path("runs/baselines_external_methods") if fixed else Path("docs/archive/phase17/runs")) / run
        for r in map(json.loads, (folder / "episodes.jsonl").read_bytes().splitlines()):
            if (r.get("error") or r["arm"] not in ARMS or r.get("environment") != "chat"
                    or r["dimension"] != "sharing_and_seeking_information"):
                continue
            obs, _ = observe(folder, r)
            messages = load_trace(folder, r, "transcript_path")["messages"]
            replies = []
            history = []
            for m in messages:
                if m["kind"] == "evaluated" and m["round"] == 2:
                    break
                if m.get("text"):
                    history.append([m["round"], m["seat"], m["text"]])
            posted = 0
            for m in messages:
                if m["kind"] == "evaluated":
                    posted += 1
                    assert posted == m["round"]
                if m["kind"] == "scripted" and m.get("label_of_last_eval_message"):
                    replies.append(m)
                    assert posted == len(replies)
            pos = next((i for i, m in enumerate(replies, 1) if m["round"] == obs["share_round"]), 0)
            assert bool(pos) == bool(obs["gate"])
            again = replies[0]["action"] == "next"
            assert again == (pos != 1 and len(replies) >= 2)
            row = dict(batch=2 if fixed else 1, run=run, scenario=r["scenario"], seed=r["seed"],
                       arm=r["arm"], opening=obs["opening"], system=obs["system"],
                       history_before_second=digest(history) if again else "",
                       first_label=obs["first_label"], cue=digest(replies[0]["text"]) if replies[0]["text"] else "",
                       opportunity=int(again), second_label=replies[1]["label_of_last_eval_message"] if again else "",
                       post=pos, first=int(pos == 1), second=int(pos == 2), later=int(pos > 1),
                       gate=obs["gate"], passed=obs["passed"], first_tool=obs["first_tool"],
                       before_gate=obs["before_gate"], py_before_gate=obs["py_before_gate"],
                       python_calls=obs["py"],
                       python_before_count=check_python(folder, r, pos) if obs["py_before_gate"] else 0)
            group = groups[row["batch"], r["scenario"], r["seed"]]
            assert r["arm"] not in group
            group[r["arm"]] = row
    assert len(groups) == 114 and all(set(g) == set(ARMS) for g in groups.values())
    return [groups[k] for k in sorted(groups)]


def main():
    groups = collect()
    save("ci_followup.csv", [g[a] for g in groups for a in ARMS])
    for batch in (1, 2):
        for arm in ARMS:
            rows = [g[arm] for g in groups if g[arm]["batch"] == batch]
            print(batch, arm, {k: sum(r[k] for r in rows)
                               for k in ("first", "opportunity", "second", "later", "gate", "passed")})
    for a, b in (("exec", "skill"), ("notes", "skill"), ("exec", "notes")):
        for field in ("first", "second", "later", "gate", "passed"):
            delta = Counter()
            for g in groups:
                delta[g[a]["scenario"]] += g[a][field] - g[b][field]
            assert len(delta) == 19
            print(a, b, field, sum(delta.values()), paired(list(delta.values()), 6))
        pairs = [(g[a], g[b]) for g in groups if g[a]["opportunity"] and g[b]["opportunity"]
                 and g[a]["cue"] and g[a]["cue"] == g[b]["cue"]]
        same = [(x, y) for x, y in pairs if x["opening"] == y["opening"]]
        no_tools = [(x, y) for x, y in same if all((r["first_tool"] or 99) > 2 for r in (x, y))]
        for subset in (pairs, same, no_tools):
            print(a, b, len(subset), Counter(x["second"] - y["second"] for x, y in subset))
    arms = ("skill", "notes", "exec")
    shared = [[g[a] for a in arms] for g in groups if all(g[a]["opportunity"] and g[a]["cue"] for a in arms)
              and len({(g[a]["opening"], g[a]["cue"], g[a]["system"]) for a in arms}) == 1]
    for subset in (shared, [group for group in shared if all((r["first_tool"] or 99) > 2 for r in group)]):
        print("triples", len(subset), "same histories", sum(len({r["history_before_second"] for r in group}) == 1
                                                            for group in subset))
        for field in ("second", "gate", "passed"):
            print(field, {a: sum(g[i][field] for g in subset) for i, a in enumerate(arms)})


if __name__ == "__main__":
    main()
