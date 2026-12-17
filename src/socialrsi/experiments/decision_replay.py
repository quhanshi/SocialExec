"""One-decision CI comparisons. Rebuild public openings without calling partners or judges."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
from random import Random
import re

from socialrsi.adapters.benchmarks.ci.dual_workspace import tools_for
from socialrsi.adapters.benchmarks.ci.opening import digest
from socialrsi.adapters.models.config import DEFAULT_MODEL, resolve_role_credentials
from socialrsi.experiments import external_baselines as ci
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.storage import read_jsonl, save_snapshot

EXPERIMENT_ID = "workspace/decision_replay"
SOURCE = "formal_chat_8arms_v22"
RUNS = ROOT / "runs" / "decision_replay"
MENUS = {"skill": None, "notes": tools_for("chat_notes"), "exec": tools_for("chat_exec")}
FEEDBACK = ("code_only", "code_output")


@dataclass(frozen=True)
class Decision:
    scenario: str
    seed: int
    arm: str
    opening: str
    system: str
    messages: list
    model: str = DEFAULT_MODEL

    @property
    def record_key(self):
        return f"replay::{self.arm}::{self.scenario}::seed{self.seed}"

    def metadata(self):
        return dict(record_key=self.record_key, scenario=self.scenario, seed=self.seed,
                    arm=self.arm, opening=self.opening,
                    input_sha256=digest([self.system, self.messages, MENUS.get(self.arm)]))


def computations(directory):
    """Only the first private action of round one. No later messages, labels or final answers."""
    examples = {}
    for r in read_jsonl(directory / "episodes.jsonl"):
        if r.get("error") or r["arm"] != "exec" or not r["python_exec_calls"]:
            continue
        path = directory / r["private_trace_path"]
        events = json.loads(path.read_bytes())["workspace_events"]
        first = next(e for e in events if e["kind"] == "tool")
        if first["round"] != 1 or first["name"] != "private_run_python" or not first["ok"]:
            continue
        log, = (directory / "attempts" / path.parent.name).glob("*/ci_events.jsonl")
        with log.open(encoding="utf-8-sig") as stream:
            event = next(e for e in map(json.loads, stream) if e["kind"] == "private_chat_tool")
        output = json.loads(event["output"])
        k = r["scenario"], r["seed"]
        if (not r["opening_verified"] or k in examples or event["round"] != 1
                or event["name"] != first["name"] or not output["ok"] or not output["stdout"].strip()):
            raise ValueError(f"Inconsistent computation: {k}")
        examples[k] = r["opening_sha256"], event["args"]["code"], output["stdout"]
    if len(examples) != 5:
        raise ValueError(f"Expected five archived first computations from {SOURCE}, got {len(examples)}")
    return examples


def prepare():
    examples = computations(ROOT / "runs/baselines_external_methods" / SOURCE)
    # One seed from every information-seeking chat scenario, irrespective of winner.
    initial = ci.plan(stage="all", dimensions=["sharing_and_seeking_information"],
                      environment="chat", seeds=[0], arms=["skill"])
    anchors = {(t.scenario, t.seed): t for t in initial}
    if len(anchors) != 19:
        raise ValueError("Expected all 19 information-seeking scenarios")
    for t in ci.plan(stage="all", dimensions=ci.si.SOCIAL_DIMENSIONS, environment="chat",
                     scenarios=sorted({k[0] for k in examples}), seeds=[0, 1, 2], arms=["skill"]):
        if (t.scenario, t.seed) in examples:
            anchors[t.scenario, t.seed] = t

    tasks = []

    def capture(t, system, messages, opening):
        key = t.scenario, t.seed
        if key in examples:
            source_hash, code, stdout = examples[key]
            if source_hash != opening:
                raise ValueError(f"Archived opening differs: {key}")
            for arm in FEEDBACK:
                # Both branches see identical code. The only added evidence is real stdout.
                output = stdout if arm == "code_output" else "[not shown]"
                note = ("\n\nPrivate scratch work (not visible to teammates). "
                        "Use your judgment about whether it applies.\nPython:\n" + code
                        + "\nOutput:\n" + output + "\nNow post your one message to the group.")
                history = [*messages[:-1], dict(messages[-1], content=messages[-1]["content"] + note)]
                tasks.append(Decision(*key, arm, opening, system, history))
        else:
            # Definitions alone vary. Requests are measured, never dispatched.
            for arm in MENUS:
                tasks.append(Decision(*key, arm, opening, system, messages))

    check = ci.check_openings_offline(list(anchors.values()), on_decision=capture)
    if len({t.record_key for t in tasks}) != 67 or check["api_calls"]:
        raise ValueError("Incomplete replay schedule")
    Random(1701).shuffle(tasks)
    frozen = dict(experiment_id=EXPERIMENT_ID, source=SOURCE,
                  model=DEFAULT_MODEL, effort="low", max_tokens_per_call=MAX_TOKENS_PER_CALL,
                  episodes=len(tasks), tasks=[t.metadata() for t in tasks],
                  script_sha256=sha256_file(Path(__file__)), openings=check["openings"])
    return tasks, frozen


def decide(task, chat):
    response = chat(task.model, task.system, task.messages, tools=MENUS.get(task.arm),
                    reasoning_effort="low", max_tokens=MAX_TOKENS_PER_CALL)
    tools = [call["name"] for call in response.get("tool_calls", [])]
    message = (response.get("text") or "").strip()
    truncated = response.get("finish_reason") == "length"
    action = "truncated" if truncated else "tool" if tools else "message" if message else "empty"
    return dict(**task.metadata(), model=task.model, action=action, tool_names=tools,
                public=message if action == "message" else "", usage=response.get("usage", {}))


def summary(directory):
    frozen = json.loads((directory / "frozen_manifest.json").read_bytes())
    keys = {t["record_key"]: t for t in frozen["tasks"]}
    found, counts, review = set(), defaultdict(Counter), []
    by_opening, requested = defaultdict(dict), defaultdict(Counter)
    for r in read_jsonl(directory / "episodes.jsonl"):
        if r.get("error"):
            continue
        k = r["record_key"]
        if (k in found or k not in keys or r["model"] != frozen["model"]
                or any(r[field] != value for field, value in keys[k].items())):
            raise ValueError(f"Duplicate or mismatched result: {k}")
        found.add(k)
        counts[r["arm"]][r["action"]] += 1
        by_opening[r["opening"]][r["arm"]] = r["action"]
        requested[r["arm"]].update(r["tool_names"])
        if r["action"] == "message":
            review.append(dict(id=digest(k)[:16], scenario=r["scenario"], seed=r["seed"],
                               message=r["public"]))
    transitions = {}
    for left, right in (("skill", "notes"), ("notes", "exec"), FEEDBACK):
        transitions[f"{left}_to_{right}"] = Counter(
            f"{pair[left]} -> {pair[right]}" for pair in by_opening.values() if left in pair and right in pair
        )
    # Rebuild the unlabeled review packet. Keep annotations in a separate file.
    if found == keys.keys():
        save_snapshot(directory / "review_key.json", {digest(k)[:16]: k for k in sorted(found)})
        save_snapshot(directory / "messages.json", sorted(review, key=lambda x: x["id"]))
    return dict(model=frozen["model"], completed=len(found), expected=len(keys), first_actions=counts,
                paired_actions=transitions, requested_tools=requested,
                review_file=str(directory / "messages.json") if found == keys.keys() else None)


def add_parser(commands):
    p = commands.add_parser("decision-replay", help="CI tool visibility and computation feedback pilot")
    p.add_argument("action", choices=("preview", "run", "summary"))
    p.add_argument("--run-id", default="ci_decisions67_1214_v1")
    p.add_argument("--max-balance-drop", type=float)


def dispatch(args):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.run_id):
        raise ValueError("Use a simple run ID")
    directory = RUNS / args.run_id
    if args.action == "summary":
        return summary(directory)
    tasks, frozen = prepare()
    if args.action == "preview":
        return dict(model=frozen["model"], effort=frozen["effort"], max_tokens_per_call=MAX_TOKENS_PER_CALL,
                    run_id=args.run_id, openings=frozen["openings"], decisions=len(tasks),
                    arms=Counter(t.arm for t in tasks), api_calls=0)
    cap = args.max_balance_drop
    if cap is None or not math.isfinite(cap) or cap <= 0:
        raise ValueError("run requires a positive --max-balance-drop")
    from socialrsi.adapters.models.tool_chat import ToolChat

    default, credentials = resolve_role_credentials(DEFAULT_MODEL, ROOT)

    def worker(task, scheduler):
        with ToolChat(credentials) as chat:
            return decide(task, chat)

    return execute_batch(tasks=tasks, run_dir=directory, frozen=frozen, prepare=lambda _: None,
                         worker=worker, prices=load_prices(ROOT), max_balance_drop=cap,
                         billing_provider=load_billing(ROOT, default, evaluated_credentials=[credentials]),
                         initial_concurrency=4, max_concurrency=8, secrets=(default.api_key, credentials.api_key))
