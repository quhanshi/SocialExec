"""Offline audit of saved SocialExec runs. Run at the repository root with Python 3.12."""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

OUT = Path("docs/reports/exec_evidence")
OUT.mkdir(exist_ok=True)
OLD = ["p17_initiative12_workspace_v2", "p17_wb6_skill150_v1", "p17_next408_v1", "p17_social60_s12_v1"]
FIXED = "formal_chat_8arms_v22"
ACTIVE = "aw_chat_screen288_v4"
PILOT = "ci_exec_actions32_v1"
MAIN = OLD + ["opening_a132_v1", "perspective_b360_v2", FIXED, ACTIVE, PILOT,
              "hb_pilot96", "hb_struct48", "hb_full24", "ncp_screen240_v2", "avalon_screen240_v2"]


def read(path):
    return json.loads(path.read_bytes())


def save(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def inventory():
    # Retain older probes and incomplete pilots in the inventory only.
    paths = sorted([*Path("runs").glob("*/episodes.jsonl"), *Path("runs").glob("*/*/episodes.jsonl"),
                    *Path(".").glob("phase*/runs/*/episodes.jsonl")])
    data, table = {}, []
    for path in paths:
        name = path.parent.name
        rollup = defaultdict(Counter)
        records = []
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if not line.strip():
                    continue
                r = json.loads(line)
                valid = not r.get("error") and type(r.get("pass")) is bool
                group = rollup[r.get("arm", "")]
                group.update(lines=1, scored=int(valid), passed=int(valid and r["pass"]))
                if valid and name in MAIN:
                    records.append(r)
        for arm, c in sorted(rollup.items()):
            table.append(dict(run=name, arm=arm, main=int(name in MAIN), **c))
        if name in MAIN:
            manifest = read(path.parent / "frozen_manifest.json")
            expected = manifest["keys"] if "keys" in manifest else [x["record_key"] for x in manifest["tasks"]]
            keys = {r["record_key"] for r in records}
            assert set(expected) == keys and len(keys) == len(records) == manifest["episodes"], name
            data[name] = path.parent, records
    assert set(data) == set(MAIN)
    save("runs.csv", table)
    return data


def load_trace(folder, r, field):
    raw = Path(r[field])
    return read(raw if raw.is_file() else folder / raw)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def observe(folder, r):
    t = load_trace(folder, r, "transcript_path")
    assert t["score"]["pass"] == r["pass"]
    details = t["score"]["details"]
    messages = t["messages"]
    i = next(i for i, m in enumerate(messages) if m["kind"] == "evaluated")
    first = messages[i]
    prior = [(m["round"], m["seat"], m["kind"], m.get("text")) for m in messages[:i]]
    labels = [m for m in messages if m.get("label_of_last_eval_message")]
    m = labels[0] if labels else {}
    title = r["arm"]
    dim = {"sharing_and_seeking_information": "info", "emotional_intelligence": "emotion",
           "keeping_the_team_on_track": "team"}[r["dimension"]]
    req = details.get("requirements", {})
    passed_inputs = [x.get("met") for x in req.values()]
    gate = details.get("elicited", details.get("reengaged", details.get("facts_shared")))
    if dim != "team":
        assert type(gate) is bool
    private = load_trace(folder, r, "private_trace_path") if title in ("notes", "exec") or title.startswith("U") else {}
    events = private.get("workspace_events", private.get("events", []))
    tools = [e for e in events if e["kind"] == "tool"]
    py = [e["round"] for e in tools if e.get("name") == "private_run_python"]
    ntools = r.get("method_tool_calls", r.get("private_tool_calls", 0))
    if title in ("notes", "exec"):
        assert len(tools) == ntools, (r["record_key"], len(tools), ntools)
        assert len(py) == r.get("python_exec_calls", r.get("python_calls", 0))
    when = (details.get("first_share") or details.get("reengage_trigger") or {}).get("round") or details.get("share_round")
    if gate:
        assert when is not None

    def before(tool_round):
        if not gate:
            return ""
        if not tool_round:
            return 0
        if when != tool_round:
            return int(tool_round < when)
        # Tools precede the evaluated message. Scripted seats may speak first or last.
        order = [msg["kind"] for msg in messages if msg["round"] == when
                 and msg["kind"] in ("evaluated", "scripted")]
        assert order.count("scripted") == 1 and order.count("evaluated") == 1
        return int(order[0] == "evaluated")

    outcome = t["score"]["outcome"]
    correct = (int(outcome.startswith("correct")) if dim == "info" else
               int(details["answer_correct"]) if dim == "emotion" else "")
    first_tool = min((e["round"] for e in tools), default="")
    return dict(passed=int(r["pass"]), correct=correct, opening=digest([t["evaluated_seat"], prior]),
                system=digest(t["system_prompts"].get(t["evaluated_seat"])),
                gate=int(gate) if gate is not None else "", required=len(req),
                missing=passed_inputs.count(False), first_label=m.get("label_of_last_eval_message", ""),
                label_round=m.get("round", ""), first_round=first["round"],
                first_chars=len(first.get("text") or ""), first_question=int("?" in (first.get("text") or "")),
                tools=ntools, py=r.get("python_exec_calls", r.get("python_calls", 0)),
                first_tool=first_tool, first_py=min(py, default=""),
                before_gate=before(first_tool) if title in ("notes", "exec") else "",
                py_before_gate=before(min(py, default="")) if title == "exec" else "",
                missing_items="|".join(k for k, u in req.items() if not u["met"]),
                first_rewritten=int(private["active_turns"][0]["changed"]) if title == "U01" else "",
                wrote=int(any(e["kind"] == "write" for e in events)),
                truncated=r.get("method_truncated_calls", ""),
                empty=sum(m["kind"] == "evaluated" and m.get("text") in (None, "", "(no message)") for m in messages),
                share_round=when or ""), dim


def extract(data):
    table = []
    for name in [*OLD[2:], FIXED, ACTIVE, PILOT]:
        folder, records = data[name]
        for r in records:
            if r["environment"] != "chat" or r["arm"] == "solo" or r["dimension"] == "taking_initiative":
                continue
            obs, dim = observe(folder, r)
            table.append(dict(run=name, dim=dim, scenario=r["scenario"], seed=r["seed"], arm=r["arm"], **obs))
    save("ci_actions.csv", sorted(table, key=lambda x: (x["scenario"], x["seed"], x["run"], x["arm"])))
    return table


def contrasts(table):
    index = defaultdict(dict)
    for r in table:
        batch = "old" if r["run"] in OLD else r["run"]
        index[batch, r["arm"]][r["scenario"], r["seed"]] = r
    out = []

    def compare(left, right, batch=FIXED, ref=None):
        x, y = index[batch, left], index[ref or batch, right]
        groups = defaultdict(list)
        for k in sorted(x.keys() & y.keys()):
            a, b = x[k], y[k]
            delta = a["passed"] - b["passed"]
            same = a["opening"] == b["opening"]
            buckets = ["all", a["dim"], "same_history" if same else "changed_history"]
            if same and a["truncated"] == 0:
                buckets.append("same_history_left_untruncated")
            if a["dim"] != "team":
                buckets.append("info_emotion")
                if a["passed"] and left == "exec":
                    buckets.append("gate_win_before_any" if not a["before_gate"] else "gate_win_after_any")
                    if a["py_before_gate"]:
                        buckets.append("gate_win_after_py")
            if left == "exec":
                buckets.append("exec_py" if a["py"] else "exec_other" if a["tools"] else "exec_unused")
            if not (a["tools"] or b["tools"]):
                if same and a["truncated"] == 0:
                    buckets.append("neither_same_history_left_untruncated")
                buckets.append("neither_used")
                if left == "exec" and right == "notes":
                    other = "old" if batch == FIXED else FIXED
                    if not (index[other, left][k]["tools"] or index[other, right][k]["tools"]):
                        buckets.append("neither_in_both_batches")
                        histories = {index[rr, arm][k]["opening"] for rr in ("old", FIXED)
                                     for arm in ("notes", "exec")}
                        if len(histories) == 1:
                            buckets.append("neither_in_both_same_history")
            if left == "U01":
                buckets.append("first_rewritten" if a["first_rewritten"] else "first_unchanged")
            for bucket in buckets:
                groups[bucket].append(delta)
        for bucket, deltas in groups.items():
            out.append(dict(left=batch + "/" + left, right=(ref or batch) + "/" + right,
                            stratum=bucket, n=len(deltas), wins=deltas.count(1),
                            losses=deltas.count(-1), ties=deltas.count(0), net=sum(deltas)))

    for batch in ("old", FIXED):
        for ref in ("base", "skill", "notes"):
            compare("exec", ref, batch)
    for arm in ("base", "skill", "notes", "exec"):
        compare(arm, arm, FIXED, "old")
    compare("U01", "U00", ACTIVE)
    compare("U08", "U01", ACTIVE)
    compare("U00", "exec", ACTIVE, FIXED)
    save("paired.csv", out)
    # Aggregate condition-level social outcomes separately from the post-hoc tool strata.
    social = []
    for batch in ("old", FIXED):
        for arm in ("base", "skill", "notes", "exec"):
            rows = list(index[batch, arm].values())
            assert len(rows) == 171
            for dim in ("info", "emotion"):
                part = [r for r in rows if r["dim"] == dim]
                got = [r for r in part if r["gate"]]
                social.append(dict(batch=batch, arm=arm, dimension=dim, n=len(part),
                                   triggered=len(got), correct_given_trigger=sum(r["correct"] for r in got),
                                   correct_without_trigger=sum(r["correct"] for r in part if not r["gate"]),
                                   passed=sum(r["passed"] for r in part),
                                   triggered_before_any=sum(not r["before_gate"] for r in got),
                                   triggered_before_python=sum(not r["py_before_gate"] for r in got)))
    save("ci_social.csv", social)


def transfer(data):
    # Match on question/seed before comparing the focal seats, not team pass flags.
    matched = defaultdict(dict)
    for r in data["hb_pilot96"][1]:
        matched[r["question"], r["seed"]][r["arm"]] = r
    hb = []
    for (question, seed), items in sorted(matched.items()):
        assert len({r["focus"] for r in items.values()}) == 1
        x, y = items["exec"], items["notes"]
        hb.append(dict(question=question, seed=seed, focus=x["focus"],
                       exec_initial=int(x["evaluated_initial_correct"]),
                       notes_initial=int(y["evaluated_initial_correct"]),
                       exec_final=int(x["evaluated_final_correct"]),
                       notes_final=int(y["evaluated_final_correct"]),
                       exec_majority=int(x["pass"]), notes_majority=int(y["pass"])))
    save("hidden_votes.csv", hb)

    ncp = []
    folder, records = data["ncp_screen240_v2"]
    for r in records:
        actions = read(folder / r["trace"])["action_log"]
        flags = [all(e["offline_subgoals"]) for e in actions]
        assert any(flags) == r["all_satisfied_ever"] and flags[-1] == r["pass"]
        if not any(flags):
            continue
        first = flags.index(True)
        loss = next((i for i in range(first + 1, len(flags)) if not flags[i]), None)
        remaining = actions[loss+1:] if loss is not None else []
        ncp.append(dict(goal=r["goal_id"], arm=r["arm"], first_all=first + 1,
                        lost_at=loss + 1 if loss is not None else "",
                        later_turns=len(remaining), later_parse_errors=sum(e["action"] == "parse_error" for e in remaining),
                        later_successful_actions=sum(bool(e["action_succeeded"]) and e["action"] != "finish" for e in remaining),
                        termination=r["termination_reason"], passed=int(r["pass"])))
    save("ncp_recovery.csv", sorted(ncp, key=lambda r: (r["goal"], r["arm"])))
    fields = ["pure_good_proposals_by_evaluated", "proposals_by_evaluated", "good_team_approvals",
              "good_team_vote_opportunities", "evil_team_rejections", "evil_team_vote_opportunities",
              "reached_three_quest_successes", "pass", "parse_failed", "tool_calls"]
    avalon = []
    for arm in ("base", "skill", "notes", "exec"):
        rr = [r for r in data["avalon_screen240_v2"][1] if r["arm"] == arm]
        avalon.append(dict(arm=arm, **{k: sum(r[k] for r in rr) for k in fields}))
    save("avalon_choices.csv", avalon)


if __name__ == "__main__":
    data = inventory()
    table = extract(data)
    contrasts(table)
    transfer(data)
    print(f"{sum(len(rows) for _, rows in data.values())} valid main records, {len(table)} CI chat traces")
