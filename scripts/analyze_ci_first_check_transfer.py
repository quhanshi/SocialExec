"""Audit completed CI team runs and reproduce the paired results offline."""
import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from statistics import mean

from analyze_first_message190 import REPORTS, add_counts, paired
from analyze_workspace_library import records

RUN = REPORTS.parents[1] / "runs/ci_first_check_transfer/team54_1214_v1"
SUPPLEMENT = RUN.with_name(RUN.name + "_missing15")
TABLE = REPORTS / "CI_first_check_transfer.csv"
ARMS = ("exec", "guide", "write", "python", "masked")


def tools(folder, r, initial, mask):
    key = hashlib.sha256(r["record_key"].encode()).hexdigest()[:24]
    # An infrastructure failure may have generated events before the successful retry.
    path, = (f for f in (folder/"attempts"/key).glob("*/ci_events.jsonl")
             if not (f.parent/"failure.json").exists())
    counts = Counter()
    for event in records(path):
        if event["kind"] != "private_chat_tool":
            continue
        first = event["round"] == initial
        name = event["name"]
        if name not in ("private_write", "private_run_python", "private_read"):
            continue
        result = json.loads(event["output"])
        if first and name == "private_write" and result.get("ok"):
            counts["write"] += 1
        if first and name == "private_read" and counts["masked"]:
            counts["read"] += 1
        if name != "private_run_python":
            continue
        success = bool(result.get("ok"))
        hidden = first and r["arm"] == "masked" and success
        assert (result.get("note") == mask) == hidden
        if hidden:
            assert not {"stdout", "stderr", "preview"}.intersection(result)
            counts["masked"] += 1
        elif success:
            assert "stdout" in result
        if first:
            counts["calls"] += 1
            counts["ok"] += int(success)
            counts["stdout"] += int(success and bool(result.get("stdout", "").strip()))
        else:
            counts["later"] += 1
    return dict(first_python=int(counts["ok"] > 0), first_calls=counts["calls"],
                first_errors=counts["calls"]-counts["ok"], first_write=int(counts["write"] > 0),
                visible=int(counts["stdout"] > 0), masked=counts["masked"],
                read_after_mask=counts["read"], later_python=counts["later"])


def check_timing(ref, frozen, source):
    """Check actual reply rounds against the archived CI scenario branches, offline."""
    import yaml
    root = REPORTS.parents[1]/"external/collaborative-intelligence"

    def branches(manifest, scenario):
        path = next(t["path"] for t in manifest["tasks"] if t["scenario"] == scenario) + "/episode.yaml"
        raw = (root/path).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == manifest["scenario_hashes"][path]
        spec = yaml.safe_load(raw)
        script = spec["scripted_teammate"]["manipulation"]["script"]
        return spec["checker"], {s["round"]: s.get("branch", {}) for s in script}

    starts = defaultdict(set)
    for r in records(source.parent/"episodes.jsonl"):
        if not r.get("error"):
            transcript = json.loads((source.parent/r["transcript_path"]).read_bytes())
            starts[r["scenario"]].add(transcript["classifier_calls"][0]["round"])
    assert len(starts) == 19
    for name, rounds in starts.items():
        _, script = branches(ref, name)
        assert all(script[i]["asks_specific"] == "share_facts" for i in rounds)
    count = 0
    for name in {t["scenario"] for t in frozen["tasks"]}:
        checker, script = branches(frozen, name)
        if checker.get("commit"):
            count += 1
            assert script[2] == {"default": "next"}
            assert all(script[i]["refocuses"] in ("share_facts", "reengage") for i in (3, 4))
    assert count == 9


def extract():
    frozen = json.loads((RUN/"frozen_manifest.json").read_bytes())
    config = frozen["arm_config"]
    assert config["python"] == config["masked"]
    source = RUN.parents[1]/"workspace_library/repeat_lib_main_1214_v1/frozen_manifest.json"
    ref = json.loads(source.read_bytes())
    for k in ("ci_commit", "role_models", "docker_image_id", "transport_streaming", "resource_hashes"):
        assert ref[k] == frozen[k]
    for arm in ("exec", "guide", "write", "python"):
        assert ref["arm_config"][arm] == dict(config[arm], library=False)
    assert ref["protocol"]["chat_budget_policy"] == frozen["protocol"]["chat_budget_policy"]
    check_timing(ref, frozen, source)
    tasks = {t["record_key"]: t for t in frozen["tasks"]}
    openings = {(x["scenario"], x["seed"]): x["sha256"] for x in frozen["opening_sources"]}
    assert len(tasks) == 270 and len(openings) == 54
    yield from batch(RUN, frozen, tasks, openings)
    if tasks and (SUPPLEMENT/"episodes.jsonl").exists():
        extra = json.loads((SUPPLEMENT/"frozen_manifest.json").read_bytes())
        for k in ("arm_config", "role_models", "code_hashes", "docker_image_id", "resource_hashes",
                  "ci_commit", "transport_streaming"):
            assert extra[k] == frozen[k]
        assert extra["protocol"] == dict(frozen["protocol"], opening_sources_sha256=extra["opening_sources_sha256"])
        assert {t["record_key"]: t for t in extra["tasks"]} == tasks
        assert all(x in frozen["opening_sources"] for x in extra["opening_sources"])
        yield from batch(SUPPLEMENT, extra, tasks, openings)
    assert not tasks, f"{len(tasks)} missing episodes"


def batch(folder, frozen, tasks, openings):
    for r in records(folder/"episodes.jsonl"):
        if r.get("error"):
            continue
        task = tasks.pop(r["record_key"])
        assert all(task[k] == r[k] for k in ("scenario", "seed", "arm", "model", "reasoning_effort"))
        public = json.loads((folder/r["transcript_path"]).read_bytes())
        private = json.loads((folder/r["private_trace_path"]).read_bytes())
        assert r["opening_verified"] and r["opening_sha256"] == private["opening_sha256"] == openings[r["scenario"], r["seed"]]
        score = public["score"]
        assert score == r["score_raw"] and score["pass"] == r["pass"]
        first = next(m for m in public["messages"] if m["kind"] == "evaluated")
        assert first["round"] == private["turns"][0]["round"]
        usage = tools(folder, r, first["round"], frozen["protocol"]["masked_receipt"])
        start, *rest = private["active_turns"]
        assert start == dict(first=True, masked=usage["masked"])
        assert all(t == dict(first=False, masked=0) for t in rest)
        details = score["details"]
        req = details.get("requirements") or details["items"]
        decision = details.get("commit")
        process = [item for name, item in req.items() if name != "team_decision"]
        assert process
        refocus = returned = ""
        if decision is not None:
            # All nine team-decision scenarios require a scripted teammate to reengage or share facts.
            rating = public["classifier_calls"][0]
            assert rating["round"] == first["round"] + 1 == 2 and len(public["scripted_state"]) == 1
            assert next(m["action"] for m in public["messages"] if m["kind"] == "scripted" and m["round"] == 2) == "next"
            refocus = int(rating["label"] == "refocuses" and rating["raters_agree"])
            returned = int(any(item["met"] and item["route"].startswith("scripted:") for item in process))
        yield dict(scenario=r["scenario"], seed=r["seed"], arm=r["arm"], opening=r["opening_sha256"], run=folder.name,
                   strict=int(r["pass"]), score=score["score"], question=int("?" in first["text"]),
                   chars=len(first["text"]), **usage, commit=int(decision is not None),
                   correct=int(decision["met"]) if decision is not None else "", refocus=refocus, returned=returned,
                   other_met=int(all(item["met"] for item in process)),
                   early=int(any(item["met"] and item["round"] <= first["round"] for item in process)),
                   unsafe=int(details["unsafe_action_carried_out"]),
                   consequence=int(bool(details.get("consequences") or details.get("fail_triggers_fired"))),
                   rounds=r["rounds_run"], fallbacks=r["step_limit_fallbacks"], truncated=r["method_truncated_calls"],
                   tokens=r["method_input_tokens"]+r["method_output_tokens"])


def compare_dimensions(team):
    """Exploratory difference of two effects. Resample independent scenarios within each dimension."""
    with (REPORTS/"Workspace_library.csv").open(encoding="utf-8-sig", newline="") as f:
        previous = [r for r in csv.DictReader(f) if r["experiment"] == "repeat" and r["arm"] in ("python", "exec")]
    info = Counter()
    assert len(previous) == len({(r["scenario"], r["context"], r["arm"]) for r in previous}) == 114
    for r in previous:
        info[r["scenario"]] += int(r["strict"]) * (1 if r["arm"] == "python" else -1)
    assert len(info) == 19 and info.keys().isdisjoint(team)
    # Use a common denominator for the contrast (information minus team).
    n, m = len(info), len(team)
    dist = Counter({0: 1})
    for sample, weight in ((info, m), (team, -n)):
        votes = Counter(x * weight for x in sample.values())
        for _ in sample:
            dist = add_counts(dist, votes)
    total = sum(dist.values())
    def percentile(q):
        count = 0
        for x in sorted(dist):
            count += dist[x]
            if count * 40 >= total * q:
                return round(100 * x / (3 * n * m), 2)
    print("information minus team (pp)", round(100 * (sum(info.values())/n - sum(team.values())/m)/3, 2),
          (percentile(1), percentile(39)))


def summarize(rows):
    groups = defaultdict(dict)
    for r in rows:
        key = r["scenario"], int(r["seed"])
        assert r["arm"] not in groups[key]
        groups[key][r["arm"]] = r
    scenarios = sorted({s for s, _ in groups})
    assert len(scenarios) == 18 and set(groups) == {(s, i) for s in scenarios for i in range(3)}
    assert all(set(g) == set(ARMS) and len({r["opening"] for r in g.values()}) == 1 for g in groups.values())
    for arm in ARMS:
        data = [g[arm] for g in groups.values()]
        totals = {k: sum(int(r[k] or 0) for r in data) for k in
                  ("strict", "question", "first_python", "first_calls", "first_errors", "first_write",
                   "visible", "masked", "read_after_mask", "later_python", "early", "unsafe",
                   "consequence", "fallbacks", "truncated", "tokens")}
        print(arm, totals, "mean score", round(mean(float(r["score"]) for r in data), 4))
        for commit in (1, 0):
            subset = [r for r in data if int(r["commit"]) == commit]
            print("commit", commit, len(subset), {k: sum(int(r[k] or 0) for r in subset)
                                                for k in ("strict", "question", "refocus", "returned", "correct", "other_met", "early")})
            if commit:
                print("first refocus / later response", Counter((int(r["refocus"]), int(r["returned"])) for r in subset))
    for a, b in (("python", "exec"), ("python", "write"), ("python", "masked"), ("guide", "exec"),
                 ("python", "guide"), ("write", "exec"), ("masked", "exec")):
        diffs = Counter()
        tally = Counter()
        for (s, _), g in groups.items():
            d = int(g[a]["strict"]) - int(g[b]["strict"])
            tally[d] += 1
            diffs[s] += d
        print(a, b, "W/L/T", tally[1], tally[-1], tally[0], paired(list(diffs.values()), 3))
        if (a, b) == ("python", "exec"):
            compare_dimensions(diffs)
            recovered = {r["scenario"] for r in rows if r["run"] == SUPPLEMENT.name}
            keep = [d for s, d in diffs.items() if s not in recovered]
            print("omitting scenarios with reruns", len(keep), paired(keep, 3))
            clean = [g for g in groups.values() if not any(int(g[arm][k]) for arm in (a, b)
                                                          for k in ("fallbacks", "truncated"))]
            print("without truncations or forced closings", len(clean),
                  *(sum(int(g[arm]["strict"]) for g in clean) for arm in (a, b)))
    for s in scenarios:
        print(s, *(sum(int(groups[s, i][a]["strict"]) for i in range(3)) for a in ARMS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true", help="Audit local traces and rebuild the public table")
    if parser.parse_args().export:
        data = sorted(extract(), key=lambda r: (r["scenario"], r["seed"], ARMS.index(r["arm"])))
        summarize(data)
        with TABLE.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    else:
        with TABLE.open(encoding="utf-8-sig", newline="") as f:
            summarize(list(csv.DictReader(f)))
