"""Offline accounting and deterministic action replay, without executing model-written code."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_run as run
from social_seat import project
from socialrsi.workspace.shell import input_files
from measure import previous_replay, write


OUT = run.ROOT / "docs/reports/bash_social_1218"
TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
REPLAY_SCRIPT = re.compile(r"(?:^|[;&|\n]\s*|\s)(?:python(?:3(?:\.\d+)?)?|bash|sh)\s+(?:-B\s+)?(?:/work/|\./)?([\w./-]+\.(?:py|sh))(?=\s|$|[;&|])")
ARMS = [("A","C"), ("D","E"), ("B","C"), ("A","B"), ("A","D"), ("C","E")]


def read(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def replay(task, trace, prefixes):
    """Replay only submitted actions in the original benchmark, never private scripts."""
    bench = run.benchmark(task)
    focal = trace["focus"]
    original = trace["turns"]

    class Reader:
        actions = None
        probe_records = []

        def __init__(self, *, view, **opts):
            self.view = view
            self.turn_records = []

        def respond(self, *, system, messages, phase, round_no, seat=None, **opts):
            t = original[len(self.turn_records)]
            self.turn_records.append(t)
            check((t["phase"], t["seat"], t["round"]) == (phase, seat or focal, round_no), "Turn order")
            if t["audit"]:
                check(t["seat"] == focal and task.arm in "BCE" and t["private_step"], "Wrong tool owner")
                data = project(bench, self.view(), system, messages, t["private_step"])
                digests = {k: sha256(v).hexdigest() for k, v in input_files(**data).items()}
                check(all(a["input_sha256"] == digests for a in t["audit"]), "Private input hash mismatch")
            return t["public"]

        def snapshot_private_files(self):
            return {}

    kw = dict(skill="", agent_factory=Reader)
    if bench == "hb":
        kw["prefix"] = prefixes.get((task.seed, task.question.id), prefixes.get(task.question.id))
    record, rebuilt = run.MODULES[bench].play(task, None, **kw)
    check(len(rebuilt["turns"]) == len(original), "Unused turn")
    keys = {"hb": ("opening","initial_votes","discussion","final_votes"),
            "av": ("public_events","decision_events","forced_actions","final_score"),
            "nc": ("action_log","subgoal_history","final_score")}[bench]
    for k in keys:
        check(json.loads(json.dumps(rebuilt[k])) == trace[k], f"Replay mismatch in {task.record_key} {k}")
    return record


def stats(row, trace):
    counts = Counter()
    scripts = {}
    for t in trace["turns"]:
        calls, budget = t["call_records"], t["budget"]
        check(len(calls) == budget["model_calls"] and all(sum(c[k] for c in calls) == budget[k]
              for k in TOKENS), "Call usage")
        check(budget["input_tokens"] + budget["output_tokens"] == budget["total_tokens"]
              and 0 <= budget["reasoning_tokens"] <= budget["output_tokens"], "Budget")
        if t["seat"] != row["focus"]:
            check(not t["workspace_hint"] and not t["audit"] and not budget["tool_calls"], "Peer access")
            continue
        counts["empty"] += not t["public"].strip()
        last = calls[-1]
        diag = last.get("text_diagnostics", {})
        counts["blank_length"] += int(not t["public"].strip() and last["finish_reason"] == "length"
                                      and diag.get("raw_chars") == 0)
        counts["blank_after_filter"] += int(not t["public"].strip() and diag.get("raw_chars",0)>0
                                            and diag.get("clean_chars")==0)
        counts["no_python_tool_turns"] += int(bool(t["audit"]) and not budget["python_exec_calls"])
        if t["audit"] and not budget["python_exec_calls"]:
            counts["no_python_tool_input"] += budget["input_tokens"]
            counts["no_python_tool_output"] += budget["output_tokens"]
        counts["bad_dispatch"] += budget["tool_calls"] - len(t["audit"])
        counts["python_turns"] += budget["python_exec_calls"] > 0
        prior = dict(scripts)
        for a in t["audit"]:
            cmd = a["command"]
            counts["history_mentions"] += "_runs/" in cmd
            counts["error_traces"] += "Traceback (most recent call last)" in a["stderr"] + a["stdout"]
            counts["previous"] += previous_replay(a)
            for path in [*a["changed"], *a["deleted"]]:
                prior.pop(path, None)
                scripts.pop(path, None)
            if not a["exit_code"] and not a["warning"]:
                counts["script_rerun"] += any(m[1] in prior for m in REPLAY_SCRIPT.finditer(cmd))
            for path, digest in a["changed"].items():
                if path.endswith((".py", ".sh")):
                    scripts[path] = digest
    counts["reuse"] = int(bool(counts["script_rerun"] or counts["previous"]))
    counts["bash"] = int(row["bash_calls"] > 0)
    counts["python"] = int(row["python_exec_calls"] > 0)
    counts["w"] = int(row["imports_w"] > 0)
    counts["saved"] = int(row["saved_script"])
    return counts


def checked_rows(directory, tasks, prefixes, *, verify=True):
    plan = {t.record_key: t for t in tasks}
    spec = json.loads((directory/"frozen_manifest.json").read_bytes())
    check([t["key"] for t in spec["tasks"]] == list(plan), "Plan mismatch")
    # Read the episode snapshot first so a concurrent completion cannot outrun its journal.
    completed = list(read(directory/"episodes.jsonl"))
    attempts = defaultdict(dict)
    for req in read(directory/"requests.jsonl"):
        check(req["model"] == spec["model"] and req["record_key"] in plan, "Unexpected model or task")
        group = attempts[req["record_key"]].setdefault(req["attempt_id"], Counter())
        group["model_calls"] += 1
        group["failed"] += not req["ok"]
        for k in TOKENS:
            group[k] += req["usage"].get(k) or 0
            if req["role"] == "evaluated":
                group["focal_"+k] += req["usage"].get(k) or 0
    seen, rows = set(), []
    for r in completed:
        if r.get("error"):
            continue
        key = r["record_key"]
        check(key in plan and key not in seen, "Duplicate or unplanned episode")
        seen.add(key)
        task = plan[key]
        check(task.arm == r["arm"] and run.benchmark(task) == r["bench"], "Treatment mismatch")
        trace = json.loads((directory/r["trace"]).read_bytes())
        check(trace["record_key"] == key and trace["focus"] == r["focus"], "Trace mismatch")
        journal = attempts[key].popitem()[1]
        check(not journal["failed"] and journal["model_calls"] == r["model_calls"], key+" requests")
        for prefix in ("", "focal_"):
            turns = [t for t in trace["turns"] if not prefix or t["seat"] == r["focus"]]
            for name in TOKENS:
                check(journal[prefix+name] == r[prefix+name] == sum(t["budget"][name] for t in turns),
                      key+" "+prefix+name)
        if verify:
            rep = replay(task, trace, prefixes)
            for k in ("pass","opening_sha256","evaluated_final_correct","post_average_accuracy",
                      "native_calls_used","pure_good_proposals_by_evaluated","all_satisfied_ever"):
                check(rep.get(k) == r.get(k), key+" "+k)
            if r["bench"] == "hb":
                check(rep["focus"] == r["focus"], "Replayed focal seat")
        check(r["success"] == int(r.get("evaluated_final_correct", r["pass"])), key+" score")
        item = {k:v for k,v in r.items() if isinstance(v, (str,int,float)) and k not in (
            "trace","opening_sha256","parse_failure_reason","private_files","cost_usd")}
        item.update(stats(r,trace))
        if r["bench"] == "hb":
            item["corrected"] = int(not r["evaluated_initial_correct"] and r["evaluated_final_correct"])
            item["regressed"] = int(r["evaluated_initial_correct"] and not r["evaluated_final_correct"])
        elif r["bench"] == "nc":
            item["lost_finish"] = int(r["all_satisfied_ever"] and not r["pass"])
            item["shape"] = spec["pairs"][r["goal_id"]]["shape"]
        rows.append(item)
    extras = [dict(key=k, **group) for k, scopes in attempts.items() for group in scopes.values()]
    return rows, extras


def summarize(rows):
    compact, diffs, paired = [], [], []
    for bench in sorted({r["bench"] for r in rows}):
        arms = defaultdict(dict)
        for row in rows:
            if row["bench"] == bench:
                check(row["pair"] not in arms[row["arm"]], "Unpaired rows")
                arms[row["arm"]][row["pair"]] = row
        fields = ["success","pass","focal_turns","bash","python","w","saved","reuse","bash_calls",
                  "python_exec_calls","imports_w","bash_turns","no_python_tool_turns","python_turns","nonzero",
                  "no_python_tool_input","no_python_tool_output","blank_length","blank_after_filter",
                  "warnings","bad_dispatch","fallback","empty","timeouts","error_traces","model_calls",
                  "focal_model_calls", *TOKENS, *("focal_"+k for k in TOKENS)]
        fields += {"hb":["evaluated_initial_correct","corrected","regressed"],
                   "av":["reached_three_quest_successes","proposals_by_evaluated","pure_good_proposals_by_evaluated",
                         "good_team_vote_opportunities","good_team_approvals","evil_team_vote_opportunities",
                         "evil_team_rejections","pivotal_vote_count","parse_failed","format_repair_attempts"],
                   "nc":["all_satisfied_ever","lost_finish","any_subgoal_lost","native_calls_used",
                         "native_failed_calls","validation_error_calls","parse_error_turns"]}[bench]
        for arm in sorted(arms):
            g = list(arms[arm].values())
            sums = {k:sum(r.get(k,0) for r in g) for k in fields}
            compact.append(dict(bench=bench,arm=arm,n=len(g),**sums))
        for ref, arm in ARMS:
            pairs = sorted(arms[ref].keys() & arms[arm].keys())
            if not pairs:
                continue
            delta = []
            costs = Counter()
            for pair in pairs:
                a,b = arms[ref][pair], arms[arm][pair]
                check(a["focus"] == b["focus"], "Seat mismatch")
                if bench == "hb":
                    check(a["evaluated_initial_correct"] == b["evaluated_initial_correct"], "Prefix mismatch")
                delta.append(b["success"]-a["success"])
                for mult in (4,5):
                    for name, row in [("a",a),("b",b)]:
                        costs[mult,name] += row["focal_input_tokens"] + mult*row["focal_output_tokens"]
                paired.append(dict(bench=bench,ref=ref,arm=arm,pair=pair,delta=delta[-1],
                                   input_delta=b["focal_input_tokens"]-a["focal_input_tokens"],
                                   output_delta=b["focal_output_tokens"]-a["focal_output_tokens"]))
            n = len(delta)
            rng = Random(121818)
            samples = sorted(sum(rng.choices(delta,k=n))*100/n for _ in range(10000))
            diffs.append(dict(bench=bench,ref=ref,arm=arm,n=n,wins=delta.count(1),losses=delta.count(-1),
                              delta_pp=round(sum(delta)*100/n,2),lo=round(samples[249],2),hi=round(samples[9749],2),
                              **{f"cost_{m}x_pct":round((costs[m,"b"]/costs[m,"a"]-1)*100,2) for m in (4,5)}))
    return compact,diffs,paired


def main():
    parser = ArgumentParser()
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--partial",action="store_true")
    args = parser.parse_args()
    directory = run.RUNS / ("social_1214_smoke_v1" if args.smoke else "social_1214_v1")
    tasks,prefixes,openings = run.design(args.smoke)
    spec = json.loads((directory/"frozen_manifest.json").read_bytes())
    check(spec["code_and_data"] == run.sources(), "Frozen sources changed")
    check(spec["pairs"] == openings, "Frozen openings changed")
    rows,extra = checked_rows(directory,tasks,prefixes)
    print("Verified",len(rows),"episodes",len(tasks),"planned",len(extra),"other attempts")
    summary,deltas,pairs = summarize(rows)
    for r in summary:
        print(r["bench"],r["arm"],*(r[k] for k in ("n","success","bash","python","w","reuse",
                                                   "focal_input_tokens","focal_output_tokens")))
    if args.partial or args.smoke:
        return
    check(len(rows) == len(tasks), "Incomplete panel")
    OUT.mkdir(parents=True,exist_ok=True)
    write(OUT/"episodes.csv", sorted(rows, key=lambda r:r["record_key"]))
    write(OUT/"summary.csv", summary)
    write(OUT/"effects.csv", deltas)
    write(OUT/"paired.csv", pairs)
    if extra:
        write(OUT/"extra_attempts.csv", extra)


if __name__ == "__main__":
    main()
