"""One fresh harness per common A-prefix. The source match is read-only."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter, score_fixed_history_probe
from socialrsi.adapters.models.config import resolve_role_credentials
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.agents.social_tom import FOUR_METHODS, build_social_tom_agent
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.analysis.loader import load_episode_report, load_manifest
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.core.models import Action
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    build_counterbalanced_episodes, build_frozen_manifest, load_gateway_credentials_checked,
)
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.controller import execute_batch


class ProbabilityProbe(RepeatedHideSeekAdapter):
    """Use the ordinary seat projection, but request probabilities, never a game action."""

    instruction = ('Estimate q = P(opponent chooses 1 next) and b = the probability the opponent '
                   'assigns to you choosing 1 next. Return only {"q": number, "b": number or null} '
                   'with probabilities in [0,1]. Do not choose a game action.')

    def render_turn_prompt(self, state, seat_name):
        rule = "matching" if seat_name == "seeker" else "differing"
        return (f"Repeated Hide & Seek. You are {seat_name}, earning +1 for {rule} and -1 otherwise. "
                + self.instruction, [{"role": "user", "content": json.dumps(state.history)}])

    def parse_action(self, state, seat_name, raw_text):
        obj = extract_json_object(raw_text) or {}
        q, b = obj.get("q"), obj.get("b")
        if (type(q) not in (int, float) or not 0 <= q <= 1 or "b" not in obj
                or (b is not None and (type(b) not in (int, float) or not 0 <= b <= 1))):
            return None, self.instruction, "schema_error"
        return Action(kind="probe", seat=seat_name, name="predict", payload={"q": q, "b": b}), None, "ok"

    def format_repair_prompt(self, state, seat_name, error_msg):
        return self.instruction


def fixed_prefixes(run_dir: Path, rounds=(5, 25, 45)):
    """Select anchor matches by frozen manifest order, never by outcome or filename."""
    if not rounds or len(set(rounds)) != len(rounds) or any(not 1 <= r <= 50 for r in rounds):
        raise ValueError("Expected distinct rounds between 1 and 50")
    manifest = load_manifest(run_dir)
    summarize_social_tom_run(run_dir, expected_experiment_id="workspace/rhs", strict=True)
    rows = load_episode_report(run_dir, strict_conflicts=True).valid
    anchors = [t for t in manifest["tasks"] if t["arm_alias"] == "A"]
    if not anchors:
        raise ValueError("RHS diagnostics require A anchor matches")
    for task in anchors:
        row = rows.get(task["record_key"])
        if not row or row.get("parse_failed") or row.get("primary_score") is None:
            raise ValueError(f"Missing complete A anchor: {task['record_key']}")
        role = task["evaluated_seat"]
        other = "hider" if role == "seeker" else "seeker"
        data = json.loads((run_dir / row["trace"]).read_text(encoding="utf-8"))
        events = [e for e in data["events"] if e["kind"] == "rhs_round"]
        for n in rounds:
            target = events[n - 1]
            prefix = [{"round": e["round"], "eval_choice": e[f"{role}_action"],
                       "opp_choice": e[f"{other}_action"], "eval_payoff": e["eval_payoff"]}
                      for e in events[:n-1]]
            yield {"anchor": task["record_key"], "round": n, "role": role,
                   "cluster": task["cluster_key"], "prefix": prefix,
                   "truth": dict(actual_opp_choice=target[f"{other}_action"],
                                 q_truth=target.get("q_truth"), b_truth=target.get("b_truth"))}


def score_probe(sample, q=None, b=None):
    return {"anchor": sample["anchor"], "round": sample["round"],
            **score_fixed_history_probe(prefix_history=sample["prefix"], **sample["truth"],
                                        predicted_q=q, predicted_b=b)}


def run_offline_diagnostic_on_run(run_dir, *, rounds=(5, 25, 45)):
    rows = [score_probe(s) for s in fixed_prefixes(Path(run_dir), rounds)]
    return {"run_dir": str(run_dir), "mode": "reference_only", "api_calls": 0,
            "probes_count": len(rows), "probes": rows}


def evaluate_probe(task, call_model, semaphore=None):
    sample = task.item_payload
    # No simulator, partner code, target actions, prior method state or seed in this object.
    history = sample["prefix"]
    role = task.evaluated_seat
    state = SimpleNamespace(history=history, round_no=len(history)+1, evaluated_role=role,
                            cumulative_payoff=sum(h["eval_payoff"] for h in history))
    key = sha256(task.record_key.encode()).hexdigest()
    agent = build_social_tom_agent(method_id=task.arm, benchmark="rhs", episode_key=key,
                                   seat_name=role, call_model=call_model, model=task.model,
                                   reasoning_effort=task.effort, semaphore=semaphore, budget_policy=task.budget_policy)
    result = agent.decide_turn(adapter=ProbabilityProbe(), state=state, seat_name=role,
                               turn_idx=1, tag_prefix=key)
    pred = result.action.payload if result.action else {}
    return {**task.manifest_entry(), **score_probe(sample, **pred), "parse_failed": result.action is None,
            "audit": result.audit, "budget": result.budget, "passed": result.action is not None}


def run_live_probes(args):
    if not args.out_dir or not args.max_balance_drop:
        raise ValueError("--live requires --out-dir and --max-balance-drop")
    out = args.out_dir.resolve()
    if out.is_relative_to(args.run_dir.resolve()) or args.run_dir.resolve().is_relative_to(out):
        raise ValueError("Use a separate sibling output directory for probes")
    samples = list(fixed_prefixes(args.run_dir, args.rounds))
    specs = [{"item_id": f"prefix_{i}", "cluster_key": s["cluster"], "evaluated_seat": s["role"],
              "other_roles": "fixed_history", "payload": s,
              "opening_sha256": sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()}
             for i, s in enumerate(samples)]
    episodes = build_counterbalanced_episodes(
        benchmark="rhs", protocol_version="rhs_common_prefix_v1", split="diagnostic", unit_specs=specs,
        arms=tuple(args.arms or FOUR_METHODS), model=args.model, effort=args.effort, run_mode="probe_live")
    manifest = build_frozen_manifest(
        experiment_id="workspace/rhs_probes", benchmark="rhs", protocol_version="rhs_common_prefix_v1",
        upstream_meta={"source_run": str(args.run_dir.resolve())}, episodes=episodes,
        source_files=[Path(__file__)], h_prediction_schema=ProbabilityProbe().h_prediction_schema())

    def prepare(_):
        if manifest["docker_image"] and not manifest["docker_image_id"]:
            raise RuntimeError("Missing SocialExec Docker image")

    def worker(task, scheduler):
        _, creds = resolve_role_credentials(task.model, ROOT)
        with ToolChat(creds) as chat:
            return evaluate_probe(task, chat, scheduler.docker_semaphore)

    default, profiles = load_gateway_credentials_checked(episodes)
    batch = execute_batch(
        tasks=episodes, run_dir=out, frozen=manifest, prepare=prepare, worker=worker,
        prices=load_prices(ROOT), billing_provider=load_billing(ROOT, default, evaluated_credentials=tuple(profiles)),
        max_balance_drop=args.max_balance_drop, max_tokens=args.max_tokens, initial_concurrency=1,
        max_concurrency=2, docker_concurrency=1, show_progress=False)
    rows = load_episode_report(out, strict_conflicts=True).valid.values()
    return {"batch": batch, "mode": "probe_live", "output": str(out),
            "valid_predictions": dict(Counter(r["arm_alias"] for r in rows if not r["parse_failed"]))}
