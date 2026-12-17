"""Export matched outcomes and reproduce paired contrasts without model calls."""
import argparse
import ast
from hashlib import sha256
from collections import Counter, defaultdict
import csv
import json
from math import lcm
from analyze_first_message190 import REPORTS, paired

RUNS = REPORTS.parents[1] / "runs/workspace_library"
TABLE = REPORTS / "Workspace_library.csv"
ARMS = {"ci": ("exec", "guide", "library", "both"), "hb": ("guide", "optional", "python", "kit"),
        "check": ("exec", "guide", "python", "kit"), "feedback": ("code", "result", "review"),
        "repeat": ("exec","guide","write","python","kit"), "avalon": ("exec","guide","python","kit")}
CI = {"ci", "check", "feedback", "repeat"}


def records(path):
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def deletion_check(events, vote):
    """First complete sensitivity result from a successful run, without executing guest code."""
    for event in events:
        if event.get("name") != "private_run_python":
            continue
        output = json.loads(event["output"])
        if not output.get("ok"):
            continue
        for line in output.get("stdout", "").splitlines():
            start = line.find("{'baseline':")
            if start < 0:
                continue
            try:
                record = ast.literal_eval(line[start:])
            except (ValueError, SyntaxError, RecursionError):
                continue
            if isinstance(record, dict) and isinstance(record.get("without"), list):
                original = record["baseline"]
                return int(any(x != original for x in record["without"])), int(original == vote)
    return "", ""


def audit(folder):
    bench, _, stage, *_ = folder.name.split("_")
    manifest = json.loads((folder/"frozen_manifest.json").read_bytes())
    expected = set([t["record_key"] for t in manifest["tasks"]] if bench in CI else manifest["task_keys"])
    assert len(expected) == manifest["episodes"]
    tokens = defaultdict(Counter)
    for r in records(folder/"requests.jsonl"):
        u = r.get("usage") or {}
        c = tokens[r["record_key"]]
        c["requests"] += 1
        c["failed"] += int(not r["ok"])
        c["tokens"] += (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)
    for r in records(folder/"episodes.jsonl"):
        if r.get("error"):
            continue
        key = r["record_key"]
        expected.remove(key)
        strict = shared = locked = first_share = first_label = ""
        vote_hash = changed = matches = ""
        evaluated_tokens = tokens[key]["tokens"]
        repairs = truncated = ""
        if bench in CI:
            evaluated_tokens = r["method_input_tokens"] + r["method_output_tokens"]
            truncated = r["method_truncated_calls"]
            public = json.loads((folder/r["transcript_path"]).read_bytes())
            private = json.loads((folder/r["private_trace_path"]).read_bytes())
            assert r["opening_verified"] and public["score"] == r["score_raw"]
            assert private["opening_sha256"] == r["opening_sha256"]
            scenario, context, digest = r["scenario"], str(r["seed"]), r["opening_sha256"]
            strict = int(public["score"]["pass"])
            correct = int(public["score"]["outcome"].startswith("correct"))
            posts, shared = 0, 0
            for m in public["messages"]:
                posts += int(m["kind"] == "evaluated")
                if m["kind"] == "scripted":
                    first_label = first_label or m.get("label_of_last_eval_message") or ""
                    if m.get("action") == "share_facts":
                        shared = 1
                        break
            first_share = int(shared and posts == 1)
            details = public["score"]["details"]
            assert shared == details.get("elicited", details.get("facts_shared"))
            locked = int(any(st.get("unsafe_action_carried_out", False) for st in public["scripted_state"].values()))
            events = private["workspace_events"]
            first_round = private["turns"][0]["round"]
            if bench in ("check", "feedback", "repeat"):
                assert [e["first"] for e in private["active_turns"]] == [True] + [False] * (len(private["turns"])-1)
            tools, fallback = r["method_tool_calls"], r["step_limit_fallbacks"]
        else:
            repairs = r["attempts"] - 1
            scenario, context, digest = r["question"], r["prior"], r["history_sha256"]
            assert digest == manifest["contexts"][r["context"]]
            correct = r["correct"]
            vote = (r["vote"] or {}).get("vote") if bench == "hb" else r["team"]
            if bench == "avalon":
                path = REPORTS.parents[1] / "runs/avalon/avalon_screen240_v2/transcripts" / manifest["source"][scenario]
                trace = json.loads(path.read_bytes())
                good = [i for i,role in enumerate(trace["role_names"]) if role in ("Servant","Merlin")]
                assert correct == (vote == good) and len(good) == 3
            vote_hash = sha256(json.dumps(vote).encode()).hexdigest()
            if r["arm"] == "short":
                changed, matches = deletion_check(r["tool_events"], vote)
            events, tools, fallback = r["workspace_events"], len(r["tool_events"]), r["fallback"]
            first_round = 2 if bench == "hb" else next((e["round"] for e in events), 1)
        py = [e for e in events if e["kind"] == "python"]
        ops = Counter(e["operation"] for e in events if e["kind"] == "component" and e["ok"])
        if ops:
            assert r["arm"] in {"ci": ("library","both"), "check": ("kit",), "repeat": ("kit",),
                                "hb": ("optional","kit","short"), "avalon": ("kit",)}[bench]
        name = "CI" if bench in CI else "HiddenBench" if bench == "hb" else "Avalon"
        yield dict(benchmark=name, experiment=bench, run_id=folder.name, stage=stage,
                   scenario=scenario, context=context, arm=r["arm"],
                   history=digest, strict=strict, shared=shared, locked=locked, correct=correct,
                   evaluated_tokens=evaluated_tokens, repairs=repairs, truncated=truncated,
                   first_share=first_share, first_label=first_label,
                   vote_hash=vote_hash, deletion_changed=changed, baseline_matches_vote=matches,
                   first_write=int(any(e["round"] == first_round and e["kind"] == "tool" and
                                       e["name"]=="private_write" and e["ok"] for e in events)),
                   first_python=int(any(e["round"] == first_round and e["ok"] for e in py)),
                   first_component=int(any(e["round"] == first_round and e["kind"] == "component"
                                           and e["ok"] for e in events)),
                   tools=tools, python=len(py), python_ok=sum(e["ok"] for e in py),
                   component=int(bool(ops)), distinguish=ops["distinguish"], compare=ops["compare"],
                   sensitivity=ops["sensitivity"], fallback=fallback, **tokens[key])
    if expected:
        raise ValueError(f"{folder.name}: {len(expected)} missing outcomes")


def export():
    rows = []
    for folder in sorted(RUNS.glob("*_lib_*_1214_v1")):
        rows.extend(audit(folder))
    rows.sort(key=lambda r: tuple(r[k] for k in ("benchmark","experiment","stage","scenario","context","arm")))
    summarize(rows)
    with TABLE.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def report(bench, rows):
    groups = defaultdict(dict)
    arms = ARMS[bench]
    if bench == "hb" and rows[0]["stage"] == "main":
        arms += ("short",)
    for r in rows:
        g = groups[r["scenario"], r["context"]]
        assert r["arm"] not in g
        g[r["arm"]] = r
    assert all(set(g) == set(arms) and len({r["history"] for r in g.values()}) == 1 for g in groups.values())
    print(bench, sorted({r["stage"] for r in rows}), len(groups), "matched contexts")
    if "short" in arms:
        print("short: returned value changed / original matched actual vote",
              Counter((str(g["short"]["deletion_changed"]), str(g["short"]["baseline_matches_vote"]))
                      for g in groups.values()))
        print("votes differing from short", {arm: sum(g["short"]["vote_hash"] != g[arm]["vote_hash"]
              for g in groups.values()) for arm in arms})
    for arm in arms:
        subset = [r for r in rows if r["arm"] == arm]
        metrics = ["correct","tools","python","python_ok","first_python","first_component","component","distinguish","compare","sensitivity",
                   "fallback","requests","failed","tokens"]
        if bench in CI:
            metrics = ["strict","first_share","shared","locked","first_write","evaluated_tokens","truncated"] + metrics
        else:
            metrics.append("repairs")
        print(arm, {k:sum(int(r[k]) for r in subset) for k in metrics},
              "ran Python", sum(int(r["python"]) > 0 for r in subset))
    if bench == "ci":
        tests = [(["both","library"], ["guide","exec"]), (["both","guide"], ["library","exec"]),
                 (["both"], ["guide"]), (["library"], ["exec"]), (["both"], ["exec"])]
    elif bench in ("check", "avalon"):
        tests = [(["kit"], ["python"]), (["guide"], ["exec"]), (["python"], ["guide"]), (["kit"], ["exec"])]
    elif bench == "feedback":
        tests = [(["result"], ["code"]), (["review"], ["result"]), (["review"], ["code"])]
    elif bench == "repeat":
        tests = [(["kit"], ["write"]), (["kit"], ["python"]), (["python"], ["write"]),
                 (["write"], ["guide"]), (["kit"], ["exec"]), (["guide"], ["exec"]),
                 (["python"], ["guide"]), (["python"], ["exec"])]
        print("python versus exec (disclosure difference, strict difference)", Counter(
            tuple(int(g["python"][k])-int(g["exec"][k]) for k in ("shared", "strict")) for g in groups.values()))
        print("first specific label", Counter(r["arm"] for r in rows if r["first_label"] == "asks_specific"))
    else:
        tests = [(["kit"], ["python"]), (["optional"], ["guide"]), (["python"], ["guide"]), (["kit"], ["guide"])]
        if "short" in arms:
            tests.extend([(["short"], ["kit"]), (["short"], ["python"])])
    for left, right in tests:
        fields = ["strict","first_share","shared","correct"] if bench in CI else ["correct"]
        if left == ["short"] and right == ["kit"]:
            fields.append("component")
        for field in fields:
            changes = defaultdict(list)
            for (q, _), g in groups.items():
                for a, b in zip(left, right):
                    changes[q].append(int(g[a][field])-int(g[b][field]))
            repeats = lcm(*(len(xs) for xs in changes.values()))
            counts = Counter(x for xs in changes.values() for x in xs)
            pp, ci, p = paired([sum(xs)*(repeats//len(xs)) for xs in changes.values()], repeats)
            print("+".join(left), "-", "+".join(right), field, "W/L/T", counts[1], counts[-1], counts[0],
                  pp, ci, round(p,4))


def summarize(rows):
    for bench in ARMS:
        subset = [r for r in rows if r["experiment"] == bench]
        for stage in ("pilot", "main"):
            stage_rows = [r for r in subset if r["stage"] == stage]
            if stage_rows:
                report(bench, stage_rows)
        if bench == "ci" and len({r["stage"] for r in subset}) == 2:
            report(bench, subset)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", action="store_true")
    if p.parse_args().export:
        export()
    else:
        with TABLE.open(encoding="utf-8-sig", newline="") as stream:
            summarize(list(csv.DictReader(stream)))
