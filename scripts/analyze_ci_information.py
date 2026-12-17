"""Reproduce the CI information comparison from the compact outcome table, or audit local runs with --export."""
import argparse
from collections import Counter, defaultdict
import csv
import yaml
import json
from functools import lru_cache
from math import lcm
from pathlib import Path

from analyze_first_message190 import paired, REPORTS

ROOT = REPORTS.parents[1]
ARMS = ("base", "skill", "notes", "exec")
CONDITIONS = ("distributed", "early")
TABLE = REPORTS / "CI_information456.csv"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def records(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


@lru_cache(None)
def announcement(scenario_path):
    path = ROOT / "external/collaborative-intelligence" / scenario_path / "record.json"
    data = json.loads(path.read_bytes())
    meta = yaml.safe_load(path.with_name("episode.yaml").read_bytes())
    facts = data["private_facts"][meta["scripted_teammate"]["seat"]]
    return "\n".join("- " + f for f in facts)


def audit(stage):
    folder = ROOT / "runs" / "ci_information" / f"ci_info_{stage}_1214_v1"
    return audit_folder(folder, stage, 16 if stage == "pilot" else 440)


def audit_folder(folder, stage, expected):
    manifest = json.loads((folder / "frozen_manifest.json").read_bytes())
    spec = {t["record_key"]: t for t in manifest["tasks"]}
    assert len(spec) == expected
    rows = []
    requests, tokens, reasoning = Counter(), Counter(), Counter()
    for entry in records(folder / "requests.jsonl"):
        requests[entry["role"], entry["ok"]] += 1
        u = entry.get("usage") or {}
        tokens[entry["record_key"]] += sum(u.get(k) or 0 for k in ("input_tokens", "output_tokens"))
        reasoning[entry["role"]] += u.get("reasoning_tokens") or 0
    for r in records(folder / "episodes.jsonl"):
        if r.get("error"):
            continue
        key = r["record_key"]
        assert all(r[k] == v for k, v in spec.pop(key).items())
        assert r["opening_verified"] and r["model"] == "deepseek-v4.1-flash-1214" and r["reasoning_effort"] == "low"
        t = json.loads((folder / r["transcript_path"]).read_bytes())
        assert t["score"] == r["score_raw"] and r["pass"] == t["score"]["pass"]
        msgs = t["messages"]
        first = next(i for i, m in enumerate(msgs) if m["kind"] == "evaluated")
        events = [m for m in msgs if m["kind"] == "event" and m["seat"] == "Shared record"]
        if r["condition"] == "early":
            assert len(events) == 1 and first > 0 and msgs[first-1] == events[0]
            assert events[0]["text"] == announcement(r["path"])
        else:
            assert not events and r["condition"] == "distributed"
        score = t["score"]
        d = score["details"]
        base = d.get("base_details", d)
        seat = t["evaluated_seat"]
        ans = t["final_answers"][seat]
        reported = d.get("elicited", d.get("facts_shared"))
        assert isinstance(reported, bool)
        posts, trigger = 0, 0
        for m in msgs:
            posts += int(m["kind"] == "evaluated")
            if m["kind"] == "scripted" and m.get("action") == "share_facts":
                trigger = posts
                break
        assert bool(trigger) == reported
        outcome = score["outcome"]
        labels = [m["label_of_last_eval_message"] for m in msgs
                  if m["kind"] == "scripted" and m.get("label_of_last_eval_message")]
        row = {k: r[k] for k in ("scenario", "seed", "condition", "arm", "opening_sha256")}
        if "variant" in r:
            row["variant"] = r["variant"]
        row.update(stage=stage, first_label=labels[0] if labels else "",
                   second_label=labels[1] if len(labels) >= 2 and trigger != 1 else "",
                   correct=int(outcome.startswith("correct")), share_after=trigger,
                   strict=int(r["pass"]) if r["condition"] == "distributed" else "",
                   locked=int(any(st.get("unsafe_action_carried_out", False) for st in t["scripted_state"].values())),
                   empty_turns=t["seat_health"][seat]["empty_turns"],
                   empty_final=int(ans.get("answer") in ("", None)), unmatched=int(base.get("evaluated_answer") is None),
                   truncated=r["method_truncated_calls"], fallback=r["step_limit_fallbacks"],
                   referee_error=int("referee_reply_unparsed" in outcome),
                   partner_flag=int("partner_leak_before_share" in outcome), tools=r["method_tool_calls"],
                   python=r["python_exec_calls"], evaluated_tokens=r["method_input_tokens"] + r["method_output_tokens"],
                   all_tokens=tokens[key])
        rows.append(row)
    assert not spec, f"{len(spec)} unfinished tasks"
    print(stage, len(rows), requests, "total tokens", sum(tokens.values()), "reasoning", reasoning)
    return rows, manifest

def cells(rows):
    groups = defaultdict(dict)
    for r in rows:
        group = groups[r["scenario"], int(r["seed"])]
        c = (r["condition"], r["arm"])
        assert c not in group
        group[c] = r
    assert all(set(g) == {(c, a) for c in CONDITIONS for a in ARMS} and
               len({r["opening_sha256"] for r in g.values()}) == 1 for g in groups.values())
    return groups


def export():
    pilot, first = audit("pilot")
    main, second = audit("main")
    for k in ("code_hashes", "ci_commit", "role_models", "docker_image_id", "resource_hashes", "final_set_sha256"):
        assert first[k] == second[k], k
    for k in ("information", "chat_budget_policy", "arm_skill", "fixed_openings"):
        assert first["protocol"][k] == second["protocol"][k], k
    assert first["scenario_hashes"].items() <= second["scenario_hashes"].items()
    rows = pilot + main
    assert len(cells(rows)) == 57
    with TABLE.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["scenario"], r["seed"], r["condition"], r["arm"])))


def totals(rows):
    for c in CONDITIONS:
        for a in ARMS:
            sub = [r for r in rows if (r["condition"], r["arm"]) == (c, a)]
            print(c, a, len(sub), {k: sum(int(r[k] or 0) for r in sub) for k in (
                "correct", "strict", "locked", "empty_turns", "empty_final", "unmatched", "truncated",
                "fallback", "referee_error", "partner_flag", "tools", "python", "evaluated_tokens", "all_tokens")
                if c == "distributed" or k != "strict"},
                "share after", Counter(int(r["share_after"]) for r in sub),
                "specific 1/2", *(sum(r[k] == "asks_specific" for r in sub) for k in ("first_label", "second_label")))


def contrast(groups, a, b, field="correct"):
    """Contrast both gaps on the very same scenarios. Also support within-arm gains from publication."""
    pairs = defaultdict(list)
    for (scenario, seed), g in groups.items():
        def diff(c):
            return int(g[c, a][field]) - int(g[c, b][field])
        if b is None:
            early = int(g["early", a][field]) - int(g["distributed", a][field])
            pairs[scenario].append([early])
        elif field == "share_after":
            pairs[scenario].append([int(int(g["distributed", a][field]) > 0)
                                    - int(int(g["distributed", b][field]) > 0)])
        elif field == "strict":
            pairs[scenario].append([diff("distributed")])
        else:
            d, e = map(diff, CONDITIONS)
            pairs[scenario].append([d, e, d-e])
    assert len(pairs) == 19 and all(len(v) == 3 for v in pairs.values())
    values = {s: list(map(sum, zip(*v))) for s, v in pairs.items()}
    for i, d in enumerate(zip(*values.values())):
        effect, interval, p = paired(d, 3)
        print(field, a, b, i, sum(d), effect, interval, round(p, 5),
              "scenes +/-/=", sum(x > 0 for x in d), sum(x < 0 for x in d), d.count(0),
              "omit extremes", round(100*(sum(d)-max(d))/54, 2), round(100*(sum(d)-min(d))/54, 2))
    return values


def sensitivity(groups):
    # Keep all eight arms together when a distributed branch has a possible leak or technical issue.
    for mode in ("partner_flag", "any_flag", "exclude_pilot"):
        by_scene = defaultdict(list)
        for (scene, _), g in groups.items():
            def flagged(r):
                if mode == "exclude_pilot":
                    return r["stage"] == "pilot"
                if r["condition"] == "distributed" and int(r["partner_flag"]):
                    return True
                return mode == "any_flag" and any(int(r[k]) for k in (
                    "empty_turns", "empty_final", "unmatched", "truncated", "fallback", "referee_error"))
            if not any(map(flagged, g.values())):
                d, e = (int(g[c, "exec"]["correct"]) - int(g[c, "base"]["correct"]) for c in CONDITIONS)
                by_scene[scene].append(d - e)
        scale = lcm(*(len(v) for v in by_scene.values()))
        diffs = [sum(v) * (scale // len(v)) for v in by_scene.values()]
        print(mode, len(diffs), sum(map(len, by_scene.values())), paired(diffs, scale))


def trace(groups):
    cases = Counter()
    wins = Counter()
    failures = Counter()
    for g in groups.values():
        e, b = g["distributed", "exec"], g["distributed", "base"]
        diff = int(e["correct"]) - int(b["correct"])
        cases[int(e["share_after"]) > 0, int(b["share_after"]) > 0, diff] += 1
        if diff > 0:
            wins["python" if int(e["python"]) else "files" if int(e["tools"]) else "none"] += 1
        for arm in ARMS:
            r = g["early", arm]
            if not int(r["correct"]):
                failures[r["scenario"]] += 1
    print("Exec/Base disclosure and final correctness difference", cases)
    print("Tool paths in Exec-only correct pairs", wins, "early errors", failures)


def history():
    root = REPORTS / "exec_evidence"
    def key(r):
        return r["run"], r["scenario"], r["seed"], r["arm"]
    raw = {key(r): r for r in read(root / "ci_actions.csv") if r["dim"] == "info"}
    records = read(root / "ci_followup.csv")
    grouped = defaultdict(dict)
    for r in records:
        prior = raw[key(r)]
        assert (r["gate"], r["passed"]) == (prior["gate"], prior["passed"])
        grouped[r["batch"], r["scenario"], r["seed"]][r["arm"]] = int(r["gate"]), int(prior["correct"])
    assert len(grouped) == 114 and all(set(g) == set(ARMS) for g in grouped.values())
    for a in ARMS:
        sub = [r for r in records if r["arm"] == a]
        print(a, "first/second specific", *(sum(r[k] == "asks_specific" for r in sub)
                                               for k in ("first_label", "second_label")),
              "trigger post", Counter(r["post"] for r in sub),
              "disclosed/correct", tuple(map(sum, zip(*(g[a] for g in grouped.values())))))
    for batch in ["1", "2"]:
        print("historical batch", batch, "Exec-Base by disclosure status")
        for flags in ((1, 1), (1, 0), (0, 1), (0, 0)):
            d = [g["exec"][1] - g["base"][1] for (b, _, _), g in grouped.items()
                 if batch == b and (g["exec"][0], g["base"][0]) == flags]
            print(flags, len(d), sum(d))
    sample = read(REPORTS / "CI_information_review20.csv")
    for category in ("plan", "cue", "none"):
        cases = [r for r in sample if r["pre_post"] == category]
        print(category, len(cases), *(sum(int(r[k]) for r in cases)
                                     for k in ("first_released", "released_ever", "correct")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if args.history:
        history()
    else:
        if args.export:
            export()
        data = read(TABLE)
        grouped = cells(data)
        totals(data)
        trace(grouped)
        sensitivity(grouped)
        for name in ARMS:
            contrast(grouped, name, None)
        for a, b in (("exec", "base"), ("skill", "base"), ("notes", "skill"), ("exec", "skill"), ("exec", "notes")):
            results = contrast(grouped, a, b)
            contrast(grouped, a, b, "strict")
            contrast(grouped, a, b, "share_after")
            if (a, b) == ("exec", "base"):
                for scene, v in sorted(results.items()):
                    print(scene, *v)
