"""Fixed-prefix screen diagnostics. Stop after one choice and at most one real partner reply."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace

from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.agents.social_tom import build_social_tom_agent, resolve_method_id
from socialrsi.agents.social_tom.workspace_c import workspace_episode_metrics
from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.workspace.hanabi_faces import to_faces
from socialrsi.experiments import ct, hanabi, rhs
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode, _start_stop_timer, build_counterbalanced_episodes, build_frozen_manifest,
    load_gateway_credentials_checked,
)
from socialrsi.runtime.accounting import load_prices
from socialrsi.runtime.billing import load_billing, number
from socialrsi.runtime.controller import execute_batch, frozen_with_transport
from socialrsi.runtime.storage import load_completed_keys, read_jsonl, save_snapshot

QUEUES = {"p1": "socialtom_state_pool_p1", "p2": "socialtom_generalization_p2"}
BENCHMARKS = {"ct": ct, "hanabi": hanabi, "rhs": rhs}

ADAPTERS = {"ct": ct.ColoredTrailsAdapter, "hanabi": NativeHanabiAdapter,
            "rhs": rhs.RepeatedHideSeekAdapter}
SCOPE = ("One fresh decision plus at most one partner reply (RHS simultaneous). "
         "No continuation or estimated final score.")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class PrefixTask(SocialTomEpisode):
    """Different source histories on the same board remain separate pairs."""

    @property
    def pair_key(self):
        return f"prefix::{self.item_payload['case']}::r{self.repeat}"

    def manifest_entry(self):
        return {**super().manifest_entry(), **self.item_payload}


@dataclass(frozen=True)
class Prefix:
    label: str
    source: dict
    history: list[dict]
    visible: SimpleNamespace
    original: dict
    trace_sha256: str
    alternate_rhs: dict | None = None
    prior_views: tuple[dict, ...] | None = None

    def prior_metadata(self):
        if self.prior_views is None:
            return {}
        return {"prior_view_count": len(self.prior_views), "prior_views_sha256": _digest(self.prior_views)}

    def payload(self):
        return {"case": self.label, "turn": len(self.history) + 1, **self.prior_metadata()}

    def metadata(self):
        return {"source_key": self.source["record_key"], "trace_sha256": self.trace_sha256,
                "visible_sha256": _digest(asdict(self.visible.view)), "original": self.original,
                **self.prior_metadata()}


class _SeatOnly:
    """Use native prompt, tool projections and parsers on an isolated seat snapshot."""

    def seat_view(self, state, seat_name):
        if seat_name != state.view.seat_name:
            raise ValueError("Unavailable seat")
        return state.view

    def shell_projection(self, state, seat_name, step):
        # The workspace is new. Its displayed decision number still belongs to the game.
        return super().shell_projection(state, seat_name, state.decision)


class _CTSeat(_SeatOnly, ct.ColoredTrailsAdapter):
    pass


class _HanabiSeat(_SeatOnly, hanabi.HanabiAdapter):
    def seat_view(self, state, seat_name):
        from dataclasses import is_dataclass, replace

        view = super().seat_view(state, seat_name)
        ex = to_faces(view.extra_visible)
        history = self.public_history(state)
        for entry, move in zip(ex.get("recent_public_moves", []), history[-6:]):
            entry["summary"] = move["summary"]
        messages = tuple({**msg, "content": row["summary"]}
                         for msg, row in zip(view.visible_messages, history, strict=True))
        if is_dataclass(view):
            return replace(view, extra_visible=ex, visible_messages=messages)
        return SimpleNamespace(**{**vars(view), "extra_visible": ex, "visible_messages": messages})


class _RHSSeat(_SeatOnly, rhs.RepeatedHideSeekAdapter):
    pass


SEATS = {"ct": _CTSeat, "hanabi": _HanabiSeat, "rhs": _RHSSeat}


def _snapshot(adapter, state, seat):
    view = adapter.seat_view(state, seat)
    decision = 1 + sum(m.get("seat", seat) == seat for m in view.visible_messages)
    public = SimpleNamespace(view=view, decision=decision)
    if adapter.name == "ct":
        ex = view.extra_visible
        public.public_history = ex["public_history"]
        # Only the fields read by the native validator, all derivable from the seat view.
        public.game = SimpleNamespace(bin_max=ex["total_chip_pool"])
        public.actions_count = ex["actions_elapsed"]
        public.incoming_offer = ex["incoming_offer_for_me"]
        public.invalid_proposal_attempts = 0
    elif adapter.name == "hanabi":
        moves = adapter.workspace_moves(state, seat)
        public.public_log = [{"turn": move["id"], "player": move["player"], "move": move["move"],
                              "summary": msg["content"]} for move, msg in
                             zip(moves, view.visible_messages, strict=True)]
    else:
        public.history = view.extra_visible["history"]
    return deepcopy(public)


def _recorded_action(adapter, state, seat, event):
    if adapter.name == "ct":
        payload = {"action": event["outcome"], "offer": event["offer_for_actor"]}
    elif adapter.name == "rhs":
        payload = {"action": event[seat + "_action"]}
    else:
        payload = event["move"]
    action, error, _ = adapter.parse_action(state, seat, json.dumps(payload))
    if action is None:
        raise ValueError(f"Invalid recorded action: {error}")
    return action


def _trial_projection(adapter, state, seat, step):
    """Only the native seat inputs. Freeze them before applying the next recorded move."""
    if isinstance(adapter, NativeHanabiAdapter):
        # This projection is used for model context, not historical trace verification.
        adapter = hanabi.HanabiAdapter()
    projection = adapter.shell_projection(state, seat, step)
    # Older RHS adapters expose the identical visible rows only in their projection.
    moves = (adapter.workspace_moves(state, seat) if hasattr(adapter, "workspace_moves")
             else projection["parameters"]["round_history"])
    return deepcopy({**projection, "public_moves": moves})


@contextmanager
def replay(source, history, *, prior_views=None):
    """Feed back previous focal moves only. Regenerate and check every partner move."""
    adapter = ADAPTERS[source["benchmark"]]()
    seat = source["evaluated_seat"]
    state = adapter.initialize(source, seed=source["env_seed"])
    try:
        spec = getattr(state, {"ct": "board_spec", "hanabi": "deck_spec", "rhs": "seed_spec"}[adapter.name])
        if spec.split != "screen" or spec.opening_sha256() != source["opening_sha256"]:
            raise ValueError("Source opening or split changed")
        for i, expected in enumerate(history):
            actor = adapter.current_actor(state)
            if not actor or (adapter.name != "rhs" and actor != expected["player"]):
                raise ValueError(f"Prefix actor mismatch at turn {i + 1}")
            if actor == seat:
                if prior_views is not None:
                    projection = _trial_projection(adapter, state, seat, len(prior_views) + 1)
                    if len(projection["public_moves"]) != i:
                        raise ValueError("Unexpected public move cursor")
                    prior_views.append(projection)
                adapter.execute_action(state, _recorded_action(adapter, state, seat, expected))
            else:
                adapter.advance_non_evaluated(state, None)
            if len(state.events) != i + 1 or state.events[i] != expected:
                raise ValueError(f"Prefix event mismatch at turn {i + 1}")
        if adapter.current_actor(state) != seat:
            raise ValueError("Target is not a live focal decision")
        yield adapter, state
    finally:
        if hasattr(adapter, "close_state"):
            adapter.close_state(state)


def branch(adapter, state, action):
    """Native resolution. Never ask an agent to continue an open branch."""
    start = len(state.events)
    if adapter.name == "hanabi":
        before = adapter.seat_view(state, action.seat).extra_visible
    adapter.execute_action(state, action)
    own = state.events[start]
    reply = None
    if adapter.name != "rhs" and not adapter.is_terminal(state):
        if len(adapter.advance_non_evaluated(state, None)) != 1:
            raise ValueError("Expected exactly one reply")
        reply = state.events[start + 1]
    done = adapter.is_terminal(state)
    score = adapter.score(state) if done else {}
    outcome = {"action": own, "reply": reply, "terminal": done,
               "termination_reason": score.get("termination_reason", "open"),
               "terminal_score": score.get("primary_score")}
    if adapter.name == "ct":
        # Offline utilities of the selected allocation, independent of its acceptance.
        game = state.game
        pid = state.evaluated_seat_id
        code = state.public_history[start]["offer_code"]

        def gain(player, holding):
            return int(game.utility_function[game.locations[player]][holding]) - state.initial_utilities[player]

        outcome.update(deal_reached=state.agreement_reached, focal_gain=gain(pid, code),
                       other_gain=gain(1 - pid, game.flip_array[code]))
    elif adapter.name == "rhs":
        row = state.history[-1]
        choice = row["eval_choice"]
        win_if_one = choice if action.seat == "seeker" else 1 - choice
        q = row["q_truth"]
        outcome.update(action=action.payload, choice=choice, opponent_choice=row["opp_choice"],
                       payoff=row["eval_payoff"], p_win=q if win_if_one else 1 - q,
                       switched=(choice != state.history[-2]["eval_choice"]) if start else None)
    else:
        end = reply or own
        own_points = sum(own["fireworks"].values())
        outcome.update(focal_miss=own["life_lost"], partner_miss=reply and reply["life_lost"],
                       focal_points=own_points - sum(before["fireworks"].values()),
                       partner_points=reply and sum(reply["fireworks"].values()) - own_points,
                       life_delta=end["life_tokens"] - before["life_tokens"],
                       info_delta=end["information_tokens"] - before["information_tokens"],
                       critical_discards=int(own["critical_discard"]) + int(bool(reply and reply["critical_discard"])))
    return outcome


def _parse_case(label):
    parts = label.split(":")
    if len(parts) != 6 or not all(parts):
        raise ValueError(f"Expected batch:item:seat:partner:source_arm:global_turn, got {label!r}")
    batch, item, seat, partner, arm, text = parts
    bench = item.partition("_")[0]
    if batch not in QUEUES or bench not in ADAPTERS or not text.isdecimal() or text.startswith("0"):
        raise ValueError(f"Invalid case {label!r}. Choose P1/P2 screen data and a 1-based turn.")
    return bench, batch, item, seat, partner, arm, int(text)


def load_prefix(label, runs_root, upstream, *, prior_views=False):
    bench, batch, item, seat, partner, arm, turn = _parse_case(label)
    queue = json.loads((runs_root / "parallel" / QUEUES[batch] / "queue.json").read_bytes())
    job, = [job for job in queue["jobs"] if job["benchmark"] == bench]
    directory = runs_root / bench / Path(job["run_dir"].replace("\\", "/")).name
    frozen = json.loads((directory / "frozen_manifest.json").read_bytes())
    if (_digest(frozen) != job["manifest_sha256"] or frozen["split"] != "screen"
            or frozen["protocol_version"] != ADAPTERS[bench].protocol_version
            or frozen["upstream"] != upstream[bench]):
        raise ValueError(f"Source manifest or upstream mismatch: {label}")
    matches = [s for s in frozen["tasks"]
               if (s["item_id"], s["evaluated_seat"], s["other_roles"], s["arm_alias"], s["repeat"])
               == (item, seat, partner, arm, 0)]
    if len(matches) != 1:
        raise ValueError(f"Expected one source task: {label}")
    source = matches[0]
    rows = [r for r in read_jsonl(directory / "episodes.jsonl")
            if r["record_key"] == source["record_key"] and r.get("primary_score") is not None]
    if len(rows) != 1 or any(rows[0].get(k) != v for k, v in source.items()):
        raise ValueError(f"Expected one matching scored source episode: {label}")
    name = hashlib.sha256(source["record_key"].encode()).hexdigest()[:20]
    if rows[0]["trace"] != f"transcripts/{name}.json":
        raise ValueError(f"Unexpected source transcript path: {label}")
    raw = (directory / rows[0]["trace"]).read_bytes()
    trace = json.loads(raw)
    events = trace["events"]
    target = events[turn - 1] if turn <= len(events) else {}
    focal = target.get("kind") == "rhs_round" if bench == "rhs" else target.get("player") == seat
    if trace["record_key"] != source["record_key"] or not focal:
        raise ValueError(f"Missing focal turn: {label}")
    history = events[:turn - 1]
    prior = [] if prior_views else None
    with replay(source, history, prior_views=prior) as (adapter, state):
        visible = _snapshot(adapter, state, seat)
        if prior is not None:
            current = _trial_projection(adapter, state, seat, visible.decision)
            moves = current["public_moves"]
            if (len(prior) != visible.decision - 1 or len(moves) != len(history)
                    or any(v["public_moves"] != moves[:len(v["public_moves"])] for v in prior)
                    or current != _trial_projection(SEATS[bench](), visible, seat, visible.decision)):
                raise ValueError(f"Inconsistent visible trial history: {label}")
        evidence = trace["turns"][visible.decision - 1]
        # A new seat reads face ranks. Authenticate the source in its own recorded units.
        expected_view = visible.view
        if bench == "hanabi" and frozen.get("extra", {}).get("model_rank_schema") is not None:
            if frozen["extra"]["model_rank_schema"] != hanabi.FACE_SCHEMA:
                raise ValueError(f"Unsupported source rank schema: {label}")
            expected_view = hanabi.HanabiAdapter().seat_view(state, seat)
        if (evidence["round_no"] != turn or evidence["seat_name"] != seat or
                evidence["visible_evidence_summary"] != json.dumps(expected_view.extra_visible, ensure_ascii=False)[:600]):
            raise ValueError(f"Source observation mismatch: {label}")
        original = branch(adapter, state, _recorded_action(adapter, state, seat, target))
        if state.events != events[:len(state.events)] or (original["terminal"] and
                original["terminal_score"] != rows[0]["primary_score"]):
            raise ValueError(f"Original response or score mismatch: {label}")
    alternate_rhs = None
    if bench == "rhs":
        # The entire binary choice set can be resolved locally once, before any model call.
        with replay(source, history) as (adapter, state):
            opposite = {seat + "_action": 1 - original["choice"]}
            alternate_rhs = branch(adapter, state, _recorded_action(adapter, state, seat, opposite))
            if (original["opponent_choice"] != alternate_rhs["opponent_choice"] or
                    original["payoff"] != -alternate_rhs["payoff"]):
                raise ValueError("Simultaneous RHS response changed under current choice")
    return Prefix(label, source, history, visible, original, hashlib.sha256(raw).hexdigest(), alternate_rhs,
                  tuple(prior) if prior is not None else None)


def plan(args):
    labels = list(args.case)
    if args.cases_file:
        labels.extend(line.strip() for line in args.cases_file.read_text(encoding="utf-8-sig").splitlines()
                      if line.strip() and not line.lstrip().startswith("#"))
    if not labels or len(set(labels)) != len(labels):
        raise ValueError("Provide distinct cases via --case or --cases-file")
    benches = list(dict.fromkeys(_parse_case(label)[0] for label in labels))
    upstream, schemas = {}, {}
    sources = [Path(__file__), ROOT / "scripts" / "replay_social_tom_prefix.py"]
    for bench in benches:
        if len({resolve_method_id(a, benchmark=bench) for a in args.arms}) != len(args.arms):
            raise ValueError("Duplicate methods")
        module = BENCHMARKS[bench]
        deps = module.check_deps()
        if not deps["ready"]:
            raise RuntimeError(deps["error"])
        # Reuse each native experiment's source and upstream allowlist.
        native = module.build_manifest([])
        upstream[bench] = native["upstream"]
        schemas[bench] = native["h_prediction_schema"]
        sources.extend(ROOT / path for path in native["hashes"])
    # Separate native sessions, bounded even before the runtime scheduler starts.
    with ThreadPoolExecutor(max_workers=min(4, args.concurrency, args.docker_concurrency)) as pool:
        cases = pool.map(lambda label: load_prefix(label, args.runs_root, upstream, prior_views=args.prior_views),
                         labels)
        prefixes = {p.label: p for p in cases}
    first = prefixes[labels[0]].source
    tasks = []
    for bench in benches:
        units = [{**p.source, "repeat": repeat, "payload": p.payload()}
                 for repeat in range(args.repeats) for p in prefixes.values() if p.source["benchmark"] == bench]
        episodes = build_counterbalanced_episodes(
            benchmark=bench, protocol_version=ADAPTERS[bench].protocol_version, split="screen",
            unit_specs=units, arms=tuple(args.arms), model=args.model or first["model"],
            effort=args.effort or first["reasoning_effort"], run_mode="prefix_diagnostic",
        )
        tasks.extend(PrefixTask(**vars(ep)) for ep in episodes)
    manifest = build_frozen_manifest(
        experiment_id="workspace/prefix", benchmark="prefix",
        protocol_version="screen_prefix_prior_views_v1" if args.prior_views else "screen_prefix_v1",
        upstream_meta=upstream, episodes=tasks, source_files=sources, h_prediction_schema=schemas,
        extra_meta={"scope": SCOPE, **({"model_rank_schema": hanabi.FACE_SCHEMA} if "hanabi" in benches else {}),
                    "cases": {key: p.metadata() for key, p in prefixes.items()}},
    )
    return prefixes, tasks, frozen_with_transport(manifest)


def sample(task, prefix, call_model, run_dir, semaphore, *, docker_image="socialexec-ci:py312"):
    """One agent lifetime. The game state and reference answer stay outside the agent."""
    started = time.monotonic()
    seat = task.evaluated_seat
    if task.item_payload != prefix.payload() or seat != prefix.visible.view.seat_name:
        raise ValueError("Prefix does not match task")
    visible = deepcopy(prefix.visible)
    agent = build_social_tom_agent(
        method_id=task.arm, benchmark=task.benchmark, episode_key="decision", seat_name=seat,
        call_model=call_model, model=task.model, reasoning_effort=task.effort, semaphore=semaphore,
        budget_policy=task.budget_policy, docker_image=docker_image,
    )
    if prefix.prior_views is not None and getattr(agent, "with_trials", False):
        # Only advance the native archive. No earlier agent decisions, calls, files or policy.
        for projection in prefix.prior_views:
            agent.workspace.begin_turn(**deepcopy(projection))
    result = agent.decide_turn(adapter=SEATS[task.benchmark](), state=visible, seat_name=seat,
                               turn_idx=visible.decision, tag_prefix="decision")
    outcome = None
    if result.action is not None:
        if task.benchmark == "rhs":
            choice = result.action.payload["action"]
            outcome = prefix.original if choice == prefix.original["choice"] else prefix.alternate_rhs
        else:
            # No container or engine is held while waiting for the model or using Bash.
            with semaphore, replay(prefix.source, prefix.history) as (adapter, state):
                if adapter.seat_view(state, seat) != prefix.visible.view:
                    raise ValueError("Seat observation changed since preflight")
                outcome = branch(adapter, state, result.action)
    turn = {"turn_idx": visible.decision, "round_no": visible.view.round_no, "seat_name": seat,
            "error_category": result.error_category, "error_msg": result.error_msg,
            "repair_attempted": result.repair_attempted, "used_fallback": result.used_fallback,
            "budget": result.budget, "call_records": result.call_records, "audit": result.audit}
    trace = "transcripts/" + _digest(task.record_key)[:20] + ".json"
    entry = task.manifest_entry()
    save_snapshot(run_dir / trace, {**entry, "scope": SCOPE, "turns": [turn], "outcome": outcome})
    return {**entry, "trace": trace, "elapsed_s": round(time.monotonic() - started, 3),
            "parse_failed": result.action is None, "repair_attempted": result.repair_attempted,
            "outcome": outcome, **workspace_episode_metrics([turn]),
            **{k: result.budget[k] for k in ("input_tokens", "output_tokens", "reasoning_tokens",
                                            "model_calls", "tool_calls", "cost_usd")}}


def run(args):
    prefixes, tasks, manifest = plan(args)
    root = args.run_dir
    frozen = root / "frozen_manifest.json"
    if frozen.exists() and json.loads(frozen.read_bytes()) != json.loads(json.dumps(manifest, default=str)):
        raise ValueError("Frozen prefix experiment changed. Use a new run directory.")
    workspace_ready = not manifest["docker_image"] or bool(manifest["docker_image_id"])
    if args.dry_run:
        completed = load_completed_keys(root / "episodes.jsonl").intersection(manifest["keys"])
        preview = root / "preview_manifest.json"
        save_snapshot(preview, manifest)
        return {"state": "dry_run", "api_calls": 0, "manifest": str(preview), "scope": SCOPE,
                "protocol_version": manifest["protocol_version"],
                "cases": len(prefixes), "paired_units": manifest["paired_units"],
                "decisions": len(tasks), "completed": len(completed), "workspace_ready": workspace_ready,
                "model": manifest["model"], "effort": manifest["effort"], "arms": manifest["arms"],
                "remaining_call_ceiling": (len(tasks) - len(completed)) * manifest["budget"]["max_model_calls_per_turn"]}
    if not args.live or number(args.max_balance_drop) <= 0:
        raise ValueError("Live mode requires --live and a positive --max-balance-drop")
    if not workspace_ready:
        raise RuntimeError(f"Missing Docker workspace image {manifest['docker_image']}")
    credentials, profiles = load_gateway_credentials_checked(tasks)
    by_model = {c.model: c for c in profiles}
    billing = load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))

    def worker(task, scheduler):
        with ToolChat(by_model[task.model]) as chat:
            return sample(task, prefixes[task.item_payload["case"]], chat, root, scheduler.docker_semaphore,
                          docker_image=manifest["docker_image_id"] or "socialexec-ci:py312")

    if args.stop_at:
        deadline = datetime.fromisoformat(args.stop_at)
        if deadline <= datetime.now(deadline.tzinfo):
            raise ValueError("Stop time already passed")
    timer = _start_stop_timer(root, args.stop_at)
    try:
        return execute_batch(
            tasks=tasks, run_dir=root, frozen=manifest, prepare=lambda _: None, worker=worker,
            prices=load_prices(ROOT), billing_provider=billing, max_balance_drop=args.max_balance_drop,
            max_tokens=args.max_tokens, initial_concurrency=args.concurrency, max_concurrency=args.max_concurrency,
            docker_concurrency=args.docker_concurrency, show_progress=not args.no_progress,
        )
    finally:
        if timer is not None:
            timer.cancel()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Replay sources and export a preview without API calls")
    mode.add_argument("--live", action="store_true", help="Start or resume metered sampling")
    parser.add_argument("--case", action="append", default=[], help="batch:item:seat:partner:source_arm:global_turn")
    parser.add_argument("--cases-file", type=Path, help="One case per line")
    parser.add_argument("--prior-views", action="store_true",
                        help="Populate w.trials with earlier native seat projections. No previous tools or files.")
    parser.add_argument("--runs-root", type=Path, default=ROOT / "runs", help="Original runs tree")
    parser.add_argument("--run-dir", type=Path, required=True, help="Separate output directory, reused on resume")
    parser.add_argument("--arms", nargs="+", required=True)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--max-concurrency", type=int, default=16)
    parser.add_argument("--docker-concurrency", type=int, default=4)
    parser.add_argument("--max-balance-drop")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--stop-at", help="ISO 8601 time to stop scheduling and drain in-flight decisions")
    parser.add_argument("--no-progress", action="store_true")
    args = parser.parse_args(argv)
    if args.live and (args.max_balance_drop is None or number(args.max_balance_drop) <= 0):
        parser.error("--live requires a positive --max-balance-drop")
    if args.repeats < 1 or not 1 <= args.concurrency <= args.max_concurrency or args.docker_concurrency < 1:
        parser.error("Invalid repeats or concurrency")
    if args.max_tokens is not None and args.max_tokens < 1:
        parser.error("--max-tokens must be positive")
    return args


def main(argv=None):
    result = run(parse_args(argv))
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["state"] in ("dry_run", "completed") else 1
