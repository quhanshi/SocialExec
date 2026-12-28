"""Independent entry point for the 288-episode active workspace screen."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path

from socialrsi.archive import repo_path
from socialrsi.agents.active_workspace import CHAT_INTERFACE, ActiveTurn
from socialrsi.experiments import external_baselines as base
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.storage import save_snapshot

ROOT = base.ROOT
EXPERIMENT_ID = "workspace/active_workspace"
PLAN = ROOT / "experiments/active_workspace"
RUNS = ROOT / "runs/active_workspace"
ARMS = {"U00": "direct", "U01": "", "U08": "CREA", "U09": "REA",
        "U10": "CEA", "U06": "CRA", "U07": "CRE", "U11": "CREA"}
PILOT_LIMITS = {"per_arm": 0.25, "pooled_draft": 0.15, "min_episodes": 2}
CHAT_POLICY = base.DEFAULT_CHAT_POLICY


class PilotProtocolError(ValueError):
    """Valid episode records show a systematic protocol failure."""


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Study:
    def __init__(self, *, legacy=False):
        self.design = read(PLAN / "design.json")
        if self.design["arms"] != ARMS or self.design["fixed"] != "U11" or self.design["pilot"] != 32:
            raise ValueError("Unexpected ablation design")
        scenarios = self.design["scenarios"]
        sources = read(PLAN / "opening_refs.json")
        self.refs = {(r["scenario"], r["seed"]): (r["source"], r["sha256"]) for r in sources}
        if len(sources) != 36 or set(self.refs) != {(s, i) for s in scenarios for i in (0, 1)}:
            raise ValueError("Invalid opening inventory")
        model = base.LEGACY_FLASH if legacy else base.DEFAULT_MODEL
        if not legacy:
            self.design["id"] += "_1214"
        originals = base.plan(model=model, arms=["exec"], seeds=[0, 1], stage="all", scenarios=scenarios,
                              dimensions=base.si.SOCIAL_DIMENSIONS, environment="chat")
        lookup = {(t.scenario, t.seed): t for t in originals}
        with (PLAN / "schedule.csv").open(encoding="utf-8-sig", newline="") as stream:
            self.tasks = [replace(lookup[row["scenario"], int(row["seed"])], arm=row["arm"])
                          for row in csv.DictReader(stream)]
        if len(self.tasks) != 288 or len({t.record_key for t in self.tasks}) != 288:
            raise ValueError("Expected 288 unique tasks")
        for i in range(0, 288, 8):
            block = self.tasks[i:i+8]
            if len({(t.scenario, t.seed) for t in block}) != 1 or {t.arm for t in block} != ARMS.keys():
                raise ValueError("Incomplete opening block")
        dims = Counter(t.dimension for t in self.tasks)
        if sorted(dims.values()) != [96] * 3 or len({t.dimension for t in self.tasks[:32]}) != 3:
            raise ValueError("Unbalanced dimensions")
        pilot = {t.scenario for t in self.tasks[:32]}
        if not all(pilot.intersection(group) for group in
                   (scenarios[:6], scenarios[6:10], scenarios[10:14], scenarios[14:])):
            raise ValueError("Missing pilot stratum")
        self.first = {t.record_key for t in self.tasks[:32]}
        self.folder = RUNS / self.design["id"]

    def runner(self, arm, workspace):
        return None if arm == "U00" else ActiveTurn(workspace, ARMS[arm], arm == self.design["fixed"])

    def configure_scope(self, arm, scope):
        scope.chat_turn_runner = self.runner(arm, scope.workspace)
        scope.chat_interface = CHAT_INTERFACE if scope.chat_turn_runner else None

    def freeze(self, frozen, tasks, run_dir):
        refs = {(r["scenario"], r["seed"]): (r["source"], r["sha256"]) for r in frozen["opening_sources"]}
        if refs != self.refs or tasks != self.tasks or run_dir != self.folder.resolve():
            raise ValueError("Opening hashes, run path or task whitelist changed")
        frozen.update(experiment_id=EXPERIMENT_ID, use_skill=True, design=self.design, pilot_limits=PILOT_LIMITS,
                      arm_config={k: dict(workspace_mode="chat_exec", use_skill=True, flags=v,
                                          fixed=k == "U11") for k, v in ARMS.items()})
        for path in (Path(__file__).resolve(), PLAN / "design.json", PLAN / "opening_refs.json", PLAN / "schedule.csv"):
            frozen["code_hashes"][path.relative_to(ROOT).as_posix()] = base.sha(path)

    def preview(self):
        return {
            "experiment_id": EXPERIMENT_ID, "run_id": self.folder.name, "run_dir": str(self.folder),
            "episodes": len(self.tasks), "openings": len(self.refs), "pilot": len(self.first),
            "pilot_limits": PILOT_LIMITS,
            "max_tokens_per_call": CHAT_POLICY.max_tokens_per_call,
            "max_total_tokens_per_turn": CHAT_POLICY.max_total_tokens_per_turn,
            "scenarios": len(self.design["scenarios"]), "seeds": sorted({t.seed for t in self.tasks}),
            "model": self.tasks[0].model, "reasoning_effort": self.tasks[0].reasoning_effort,
            "arms": Counter(t.arm for t in self.tasks), "dimensions": Counter(t.dimension for t in self.tasks),
            "flags": ARMS, "fixed": self.design["fixed"], "schedule_sha256": base.sha(PLAN / "schedule.csv"),
            "api_calls": 0,
        }

    def check(self):
        frozen = base.preview(self.tasks, fixed_openings=True, opening_source_root=repo_path(ROOT, "phase17/runs"),
                              chat_budget_policy=CHAT_POLICY)
        self.freeze(frozen, self.tasks, self.folder)
        return base.check_openings_offline(self.tasks, opening_source_root=repo_path(ROOT, "phase17/runs"),
                                           chat_budget_policy=CHAT_POLICY, study=self)

    def validated(self, pilot=False):
        expected = {t.record_key: t for t in self.tasks}
        rows = {}
        with (self.folder / "episodes.jsonl").open(encoding="utf-8-sig") as stream:
            for line in stream:
                r = json.loads(line)
                if r.get("error") or not isinstance(r.get("pass"), bool):
                    continue
                key = r["record_key"]
                if pilot and key not in self.first:
                    continue
                t = expected[key]
                if key in rows or not r.get("opening_verified") or r["opening_sha256"] != self.refs[t.scenario, t.seed][1]:
                    raise ValueError(f"Duplicate or invalid opening: {key}")
                if (r["arm"], r["scenario"], r["seed"]) != (t.arm, t.scenario, t.seed):
                    raise ValueError("Mismatched task metadata")
                private = read(self.folder / r["private_trace_path"])
                transcript = read(self.folder / r["transcript_path"])
                messages = [m for m in transcript["messages"] if m["kind"] == "evaluated"]
                turns = private["turns"]
                active = private.get("active_turns", [])
                if not turns or len(messages) != len(turns) or len(active) != (0 if t.arm == "U00" else len(turns)):
                    raise ValueError(f"Missing or duplicate actions: {key}")
                for i, turn in enumerate(turns):
                    b = turn["budget"]
                    if (turn["round"] != messages[i]["round"] or b["model_calls"] > 6 or b["private_steps"] > 6
                            or b["tool_calls"] > 12 or b["subcalls"] > 2 or b["total_tokens"] > 65536):
                        raise ValueError(f"Invalid turn or budget: {key}")
                    if any(c["output_tokens"] > CHAT_POLICY.max_tokens_per_call for c in turn["call_records"]):
                        raise ValueError(f"Invalid per-call output budget: {key}")
                    if active:
                        trace = active[i]
                        if trace["sent"] != 1 or trace["round"] != turn["round"]:
                            raise ValueError("Invalid public action")
                        if messages[i]["text"] != (trace["public"] or "(no message)"):
                            raise ValueError("Published text differs from reviewed text")
                        for event in trace["events"]:
                            kind = event["kind"]
                            component = {"executed": "E", "capture": "C", "due": "R", "action_check": "A"}.get(kind)
                            if component and component not in ARMS[t.arm]:
                                raise ValueError("Intervention in disabled arm")
                            if (event.get("phase") == "candidate" and kind != "context_dropped"
                                    and "A" not in ARMS[t.arm]):
                                raise ValueError("Candidate intervention without A")
                rows[key] = (r, private, transcript)
        if rows.keys() != (self.first if pilot else expected.keys()):
            raise ValueError(f"Incomplete valid episodes: {len(rows)}")
        if pilot:
            report = pilot_report(rows)
            save_snapshot(self.folder / "pilot_check.json", report)
            if not report["ok"]:
                raise PilotProtocolError("Pilot protocol failed. See pilot_check.json")
        return rows

    def scheduler(self, **kwargs):
        study = self

        class GatedScheduler(AdaptivePoolScheduler):
            def run_all(self, items, worker_fn, **options):
                first = [item for item in items if item["key"] in study.first]
                rest = [item for item in items if item["key"] not in study.first]
                result = super().run_all(first, worker_fn, **options)
                if result["completed_count"] != len(first) or result["stop_reason"]:
                    return result
                try:
                    study.validated(pilot=True)
                except PilotProtocolError:
                    result.update(stop_reason="pilot_protocol_failed", deferred_count=len(rest))
                    return result
                if not rest:
                    return result
                progress = options.get("on_progress")
                if progress:
                    def update(snap):
                        progress({**snap, "completed": snap["completed"] + len(first)})
                    options["on_progress"] = update
                final = super().run_all(rest, worker_fn, **options)
                final["completed_count"] += len(first)
                final["results"] = result["results"] + final["results"]
                final["wall_clock_s"] += result["wall_clock_s"]
                return final

        return GatedScheduler(**kwargs)


def review_counts(trace):
    """A public rescue without a candidate is not a revision, even for older traces."""
    events = trace["events"]
    valid = (bool(trace["draft"].strip() and trace["public"].strip())
             and trace["public"] != "(no message)"
             and not any(e["kind"] in ("invalid_review", "missing_draft") or
                         (e["kind"] == "context_dropped" and e.get("phase") == "candidate")
                         for e in events))
    return Counter(review_turns=1, effective_reviews=int(valid),
                   changed=int(valid and trace["public"].strip() != trace["draft"].strip()),
                   reported_use=int(valid and bool(trace["used"])))


def review_rates(counts):
    valid = counts["effective_reviews"]
    return {"effective_review_rate": valid / counts["review_turns"] if counts["review_turns"] else None,
            "change_rate": counts["changed"] / valid if valid else None}


def pilot_report(rows):
    """Measure protocol health only. Missing optional notes/scripts never block admission."""
    totals = {arm: Counter() for arm in (*ARMS, "pooled_draft")}
    affected = {arm: Counter() for arm in totals}
    events = {arm: Counter() for arm in ARMS}
    reviews = {group: Counter() for group in totals if group != "U00"}
    failures = []
    for record, private, transcript in rows.values():
        arm = record["arm"]
        messages = [m for m in transcript["messages"] if m["kind"] == "evaluated"]
        episode = Counter(episodes=1, turns=len(messages))
        for i, (message, turn) in enumerate(zip(messages, private["turns"])):
            episode["empty"] += (message["text"] or "").strip() in ("", "(no message)")
            episode["fallback"] += bool(turn["budget"]["step_limit_fallback"])
            episode["truncated"] += any(c["finish_reason"] in ("length", "max_tokens")
                                        for c in turn["call_records"])
            if arm == "U00":
                continue
            trace = private["active_turns"][i]
            counts = review_counts(trace)
            reviews[arm].update(counts)
            reviews["pooled_draft"].update(counts)
            kinds = Counter(e["kind"] for e in trace["events"])
            events[arm].update(kinds)
            for e in trace["events"]:
                if e["kind"] == "delivered":
                    events[arm]["note_delivered" if e.get("version") else "receipt_delivered"] += 1
            episode["missing_draft"] += bool(kinds["missing_draft"] or not trace["draft"].strip())
            episode["invalid_review"] += bool(kinds["invalid_review"])
            if i == 0 and "C" in ARMS[arm] and not kinds["capture"]:
                failures.append(f"{arm}: missing first capture prompt")
            if ("A" in ARMS[arm] and trace["draft"] and not kinds["action_check"]
                    and not any(e["kind"] == "context_dropped" and e.get("phase") == "candidate"
                                for e in trace["events"])):
                failures.append(f"{arm}: missing action check")
        for group in ((arm,) if arm == "U00" else (arm, "pooled_draft")):
            totals[group].update(episode)
            affected[group].update(k for k, n in episode.items() if n and k not in ("episodes", "turns"))

    metrics = {}
    for group, counts in totals.items():
        limit = PILOT_LIMITS["pooled_draft" if group == "pooled_draft" else "per_arm"]
        rates = {k: n / counts["turns"] for k, n in counts.items() if k not in ("episodes", "turns")}
        for name, rate in rates.items():
            if rate >= limit and affected[group][name] >= PILOT_LIMITS["min_episodes"]:
                failures.append(f"{group}: {name} {counts[name]}/{counts['turns']}")
        if group != "U00":
            rates["draft_success"] = 1 - rates["missing_draft"]
            rates["review_success"] = 1 - rates["invalid_review"]
            # Descriptive metrics only. Never gate on whether the model changed its mind.
            counts.update(reviews[group])
            rates.update(review_rates(counts))
        metrics[group] = dict(counts=counts, rates=rates, affected_episodes=affected[group])
    return dict(verified=len(rows), ok=not failures, failures=sorted(set(failures)),
                limits=PILOT_LIMITS, metrics=metrics, events=events)


def review_materials(folder, rows):
    before, actions, key = [], [], []
    for record, private, transcript in rows.values():
        messages = transcript["messages"]
        for idx, message in enumerate(messages):
            if message["kind"] != "evaluated":
                continue
            uid = hashlib.sha256(f'{record["record_key"]}:{idx}'.encode()).hexdigest()[:16]
            def visible(m):
                return {k: m.get(k) for k in ("seat", "round", "text")}
            before.append(dict(id=uid, seat=message["seat"], round=message["round"],
                               history=[visible(m) for m in messages[:idx]],
                               prior=None, valid=None, opportunity=None))
            following = []
            for m in messages[idx+1:]:
                if m["kind"] == "evaluated":
                    break
                following.append(visible(m))
            actions.append(dict(id=uid, action=visible(message), feedback=following, conflict=None))
            key.append(dict(id=uid, record_key=record["record_key"], message_index=idx,
                            private_trace=record["private_trace_path"]))
    for name, items in (("before", before), ("actions", actions), ("private_key", key)):
        save_snapshot(folder / f"review_{name}.json", sorted(items, key=lambda r: r["id"]))


def summarize(study):
    rows = study.validated()
    outcomes = {}
    totals = {arm: Counter() for arm in ARMS}
    for row, private, transcript in rows.values():
        arm = row["arm"]
        outcomes[arm, row["scenario"], row["seed"]] = int(row["pass"])
        total = totals[arm]
        total.update(episodes=1, passed=int(row["pass"]))
        for t in private["turns"]:
            total.update({k: t["budget"][k] for k in ("input_tokens", "output_tokens", "model_calls", "tool_calls", "cost_usd")})
            total["truncations"] += sum(c["finish_reason"] in ("length", "max_tokens") for c in t["call_records"])
        for trace in private.get("active_turns", []):
            total.update(ev["kind"] for ev in trace["events"])
            total.update(review_counts(trace))
            for event in trace["events"]:
                if event["kind"] == "delivered":
                    total["note_delivered" if event.get("version") else "receipt_delivered"] += 1
                elif event["kind"] in ("registered", "note_saved"):
                    total[f'{event["kind"]}_{event["source"]}'] += 1
        total["empty"] += sum(not (m.get("text") or "").strip() or m["text"] == "(no message)"
                              for m in transcript["messages"] if m["kind"] == "evaluated")
    for arm, total in totals.items():
        if arm != "U00":
            totals[arm] = {**total, **review_rates(total)}
    comparisons = {}
    for a, b in [("U08", arm) for arm in ARMS if arm != "U08"] + [("U01", "U00")]:
        diff = {s: [outcomes[a, s, i] - outcomes[b, s, i] for i in (0, 1)] for s in study.design["scenarios"]}
        values = [sum(v) for v in diff.values()]
        rng = random.Random(1701)
        sample = sorted(sum(rng.choices(values, k=18)) for _ in range(20000))
        counts = Counter(x for v in diff.values() for x in v)
        comparisons[f"{a}-{b}"] = dict(wins=counts[1], losses=counts[-1], delta_pp=100*sum(values)/36,
                                        interval_pp=[100*sample[i]/36 for i in (499, 19499)],
                                        by_scenario_seed=diff)
    review_materials(study.folder, rows)
    components = {}
    for component, arm in {"C": "U09", "R": "U10", "E": "U06", "A": "U07"}.items():
        components[component] = dict(contrast=f"U08-{arm}", delta_pp=comparisons[f"U08-{arm}"]["delta_pp"],
                                     corrections=None, regressions=None, decision="pending_review")
    report = dict(arms=totals, comparisons=comparisons, components=components)
    save_snapshot(study.folder / "summary.json", report)
    return {"summary": str(study.folder / "summary.json"), "episodes": len(rows)}


def smoke(study):
    """Exercise the actual chat runners with synthetic replies and an in-memory Python receipt."""
    from socialrsi.adapters.benchmarks.ci.dual_adapter import chat_call
    from socialrsi.agents.active_workspace import ACTION, CAPTURE

    checked = {}
    for arm, flags in ARMS.items():
        ws = base.DualWorkspace("chat_exec", image="disabled-smoke")
        scope = base.EpisodeScope(model="offline", episode_id="smoke", version="manipulation",
                                  addendum="", workspace=ws, native_runner=None, usage_log=None,
                                  chat_budget_policy=CHAT_POLICY, chat_output_cap=CHAT_POLICY.max_tokens_per_call)
        study.configure_scope(arm, scope)
        runner = scope.chat_turn_runner
        if (runner is None) != (arm == "U00"):
            raise RuntimeError(f"Invalid direct chat routing for {arm}")
        ws._run_python = lambda *a, **kw: {"ok": True, "stdout": '{"status":"ok"}'}
        prompts = []
        replies = []

        def fake_call(model, system, messages, **kwargs):
            if kwargs["max_tokens"] != CHAT_POLICY.max_tokens_per_call:
                raise RuntimeError(f"Wrong model budget for {arm}")
            if ("with plain text and no tool calls" in system) != (arm == "U00") or (
                    (CHAT_INTERFACE in system) != (arm != "U00")):
                raise RuntimeError(f"Unexpected chat interface in {arm}")
            prompts.append(messages[-1]["content"])
            return {"text": replies.pop(0), "usage": {"input_tokens": 10, "output_tokens": 10}}

        ws._write("check.py", "# synthetic")
        for rnd in (1, 2):
            ws.round_no = rnd
            if runner is None:
                replies.append("sent")
            else:
                draft = {"draft": "private candidate"}
                if rnd == 1:
                    draft.update(note={"id": "item", "intent": "private item"},
                                 program={"script_path": "check.py", "inputs": ["messages"], "trigger": "inputs_changed"})
                replies.extend([json.dumps(draft), '{"public":"sent","reason":"private"}'])
            token = base.CURRENT.set(scope)
            try:
                out = chat_call(fake_call, {"name": "a", "kind": "evaluated"}, rnd, 2, "offline",
                                "synthetic", [{"role": "user", "content": "test"}],
                                _history=[], tag="smoke/manipulation/a")
            finally:
                base.CURRENT.reset(token)
            if out["text"] != "sent" or replies:
                raise RuntimeError(f"Unexpected public message or call count in {arm}")
        if runner:
            observed = (CAPTURE in prompts[0], "private item" in prompts[2],
                        any(e["kind"] == "executed" for e in runner.log[1]["events"]), ACTION in prompts[1])
            expected = ("C" in flags, "R" in flags, "E" in flags and not runner.fixed, "A" in flags)
            if observed != expected:
                raise RuntimeError(f"Unexpected intervention in {arm}: {observed}")
        checked[arm] = len(prompts)
    return {"arms_checked": len(checked), "synthetic_calls": checked, "api_calls": 0, "docker": "simulated"}


def add_parser(commands):
    parser = commands.add_parser("active-workspace", help="Active workspace screen (288 chat episodes)")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("preview", help="Show the frozen schedule and group sizes offline")
    actions.add_parser("check", help="Replay all fixed openings to decision one offline")
    actions.add_parser("smoke", help="Check all eight chat protocols with synthetic replies")
    summary = actions.add_parser("summary", help="Rebuild summary and review templates for a completed run")
    summary.add_argument("--legacy", action="store_true", help="Summarize the original Flash 1017 screen")
    run = actions.add_parser("run", help="Start or resume the fixed 288-episode run")
    run.add_argument("--max-balance-drop", required=True, type=float, help="Cumulative account drawdown cap")
    run.add_argument("--max-tokens", type=int)
    run.add_argument("--no-progress", action="store_true")
    run.add_argument("--concurrency", type=int, default=8)
    run.add_argument("--max-concurrency", type=int, default=24)
    run.add_argument("--docker-concurrency", type=int, default=4)


def dispatch(args):
    study = Study(legacy=getattr(args, "legacy", False))
    if args.action == "preview":
        return study.preview()
    if args.action == "smoke":
        return smoke(study)
    if args.action == "check":
        result = study.check()
    elif args.action == "summary":
        result = summarize(study)
    elif args.action == "run":
        if not math.isfinite(args.max_balance_drop) or args.max_balance_drop <= 0:
            raise ValueError("A positive finite balance cap is required")
        if args.max_tokens is not None and args.max_tokens <= 0:
            raise ValueError("Token cap must be positive")
        if not 1 <= args.concurrency <= args.max_concurrency or args.docker_concurrency < 1:
            raise ValueError("Invalid concurrency limits")
        result = base.execute(study.tasks, run_id=study.design["id"], runs_root=RUNS,
                              chat_budget_policy=CHAT_POLICY,
                              fixed_openings=True, opening_source_root=repo_path(ROOT, "phase17/runs"),
                              max_balance_drop=args.max_balance_drop, concurrency=args.concurrency,
                              max_concurrency=args.max_concurrency, docker_concurrency=args.docker_concurrency,
                              max_tokens=args.max_tokens, show_progress=not args.no_progress, study=study)
        if result["state"] == "completed":
            result.update(summarize(study))
        elif result.get("stop_reason") == "pilot_protocol_failed":
            result["pilot_check"] = str(study.folder / "pilot_check.json")
            result["failures"] = read(study.folder / "pilot_check.json")["failures"]
    else:
        raise ValueError(f"Unknown active workspace action: {args.action}")
    return result


if __name__ == "__main__":
    import sys
    from socialrsi.experiments.cli import main

    raise SystemExit(main(["active-workspace", *sys.argv[1:]]))
