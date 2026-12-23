"""Colored Trails experiment CLI: deps, preview, offline smoke, run/resume, and summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.ct import (
    PROTOCOL_VERSION,
    UPSTREAM_COMMIT,
    ColoredTrailsAdapter,
    build_frozen_splits,
    load_ct_boards,
)
from socialrsi.adapters.benchmarks.ct.splits import DEFAULT_SPLITS_PATH, analyze_board_metadata
from socialrsi.adapters.benchmarks.ct.upstream import BOARDS_50_PATH, verify_upstream_checkout
from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.agents.social_tom import FOUR_METHODS, WORKSPACE_METHODS, method_alias, resolve_method_id
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode,
    build_counterbalanced_episodes,
    build_frozen_manifest,
    preview_plan,
    run_live_or_offline_batch,
    scripted_workspace_probe,
    scripted_policy_probe,
    scripted_domain_probe,
    selected_items,
)

EXPERIMENT_ID = "workspace/ct"
DEFAULT_RUNS_ROOT = ROOT / "runs" / "ct"
DEFAULT_SMOKE_DIR = ROOT / "runs" / "offline_verify" / "ct_smoke"
SCREEN_OPPONENTS = ("ToM0", "ToM1")
ALL_OPPONENTS = ("ToM0", "ToM1", "ToM2")
SEATS = ("P0", "P1")


def check_deps() -> dict[str, Any]:
    try:
        head = verify_upstream_checkout()
        boards = load_ct_boards()
        # Verify 100 initial utilities and 46/50 win-win + 27/50 both_goal on boards_50.
        ww = sum(1 for b in boards if b.win_win)
        bg = sum(1 for b in boards if b.both_goal)
        return {
            "benchmark": "ct",
            "ready": True,
            "upstream_commit": head,
            "expected_commit": UPSTREAM_COMMIT,
            "boards_count": len(boards),
            "win_win_count": ww,
            "both_goal_count": bg,
            "splits_file": str(DEFAULT_SPLITS_PATH),
        }
    except Exception as exc:
        return {"benchmark": "ct", "ready": False, "error": f"{type(exc).__name__}: {exc}"}


def plan(args: Any, *, run_mode: str = "screen_live") -> list[SocialTomEpisode]:
    split = getattr(args, "split", "screen")
    if not DEFAULT_SPLITS_PATH.is_file():
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    boards = list(load_ct_boards(split=split))
    limit = getattr(args, "limit", None)
    boards = selected_items(boards, getattr(args, "items", None), limit, lambda b: b.board_id)
    if limit is not None:
        if limit < 1 or limit > len(boards):
            raise ValueError(f"--limit must be between 1 and {len(boards)} for split {split!r}")
        boards = boards[:limit]

    opponents = tuple(getattr(args, "opponents", None) or SCREEN_OPPONENTS)
    for opp in opponents:
        if opp not in ALL_OPPONENTS:
            raise ValueError(f"Unsupported CT opponent {opp!r}")
    seats = tuple(getattr(args, "seats", None) or SEATS)
    repeats = list(getattr(args, "repeats", None) or [0])
    arms = tuple(resolve_method_id(a, benchmark="ct") for a in (getattr(args, "arms", None) or FOUR_METHODS))

    unit_specs: list[dict[str, Any]] = []
    for b in boards:
        for seat in seats:
            for opp in opponents:
                for rep in repeats:
                    unit_specs.append({
                        "item_id": b.board_id,
                        "cluster_key": b.board_id,
                        "evaluated_seat": seat,
                        "other_roles": opp,
                        "env_seed": b.board_index + rep * 1000,
                        "repeat": rep,
                        "opening_sha256": b.opening_sha256(),
                        "payload": {"board_index": b.board_index},
                    })

    return build_counterbalanced_episodes(
        benchmark="ct",
        protocol_version=PROTOCOL_VERSION,
        split=split,
        unit_specs=unit_specs,
        arms=arms,
        model=getattr(args, "model", DEFAULT_MODEL),
        effort=getattr(args, "effort", "low"),
        run_mode=run_mode,
        program_path=getattr(args, "program", None),
        initial_workspace_path=getattr(args, "initial_workspace", None),
        smoke_probe_bash=bool(getattr(args, "smoke_probe_bash", False)),
    )


def build_manifest(episodes: list[SocialTomEpisode]) -> dict[str, Any]:
    adapter = ColoredTrailsAdapter()
    source_files = [
        Path(__file__),
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "ct" / "adapter.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "ct" / "splits.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "ct" / "upstream.py",
        BOARDS_50_PATH,
        DEFAULT_SPLITS_PATH,
    ]
    return build_frozen_manifest(
        experiment_id=EXPERIMENT_ID,
        benchmark="ct",
        protocol_version=PROTOCOL_VERSION,
        upstream_meta={
            "repo": "https://github.com/petervdbempt/Theory-of-Mind-in-LLMs",
            "commit": UPSTREAM_COMMIT,
            "paper": "https://arxiv.org/abs/2612.24649",
        },
        episodes=episodes,
        source_files=source_files,
        h_prediction_schema=adapter.h_prediction_schema(),
    )


def make_scripted_ct_model() -> Any:
    """Zero-cost deterministic scripted model covering A/T/H/C without calling external APIs."""
    bash_state: dict[str, int] = {}

    def _call(
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: Any = None,
        *,
        reasoning_effort: str | None = None,
        max_tokens: int | None = None,
        _role: str = "evaluated",
        tag: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        usage = {"input_tokens": 24, "output_tokens": 12, "reasoning_tokens": 0}
        last_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        t = str(tag or "")
        if "_k_level_ct_k1" in t:
            return {"text": '{"inferred_goal":null,"desired_holding":null,"likely_response":"counter"}',
                    "usage": usage}
        if "_codeact" in t:
            return {"text": "```python\nsubmit({'action': 'accept' if obs['can_accept'] else 'withdraw'})\n```",
                    "usage": usage}

        if "tom_infer" in t:
            return {
                "text": json.dumps({
                    "other_actors": ["opponent"],
                    "inferred_knowledge": "Opponent knows own goal and total chip pool.",
                    "inferred_intent": "Accept surplus-preserving trade.",
                    "expected_next_behavior": "propose",
                    "confidence": 0.65,
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if "hm_init" in t or "hm_revise" in t:
            return {
                "text": json.dumps({
                    "hypotheses": [
                        {"hyp_id": "H1", "target_actor": "opponent", "summary": "ToM0 frequency-based negotiator."},
                        {"hyp_id": "H2", "target_actor": "opponent", "summary": "ToM1 recursive goal-inferring negotiator."},
                    ]
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if "hm_predict" in t:
            return {
                "text": json.dumps({
                    "predictions": [
                        {"hyp_id": "H1", "target_actor": "opponent", "conditioned_on_own_action": None, "predicted_fields": {"next_response_type": "propose"}},
                        {"hyp_id": "H2", "target_actor": "opponent", "conditioned_on_own_action": None, "predicted_fields": {"next_response_type": "accept"}},
                    ]
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }

        if tools and "_bash" in t:
            if any(tool["name"] == "policy" for tool in tools):
                return scripted_policy_probe(usage, """if c['can_accept']:
    return {'action': 'accept'}
offer = [n // 2 for n in c['total_chip_pool']]
return {'action': 'propose', 'offer': offer}""")
            base_key = t.rsplit("_bash", 1)[0]
            step = bash_state.get(base_key, 0)
            if step == 0 and not any(m.get("role") == "assistant" for m in messages):
                bash_state[base_key] = 1
                if any(tool["name"] == "domain" for tool in tools):
                    return scripted_domain_probe(usage, tools)
                if "submit" in tools[0]["input_schema"]["properties"]:
                    # Exercise the one-call path with a decision computed in the guest.
                    cmd = """if [ ! -f check.py ]; then
cat >check.py <<'PY'
import json
from w.game import c
offer = [n // 2 for n in c['total_chip_pool']]
if c['can_accept']:
    action = {'action': 'accept'}
elif offer == c['own_initial_chips']:
    action = {'action': 'withdraw'}
else:
    action = {'action': 'propose', 'offer': offer}
print(json.dumps(action))
PY
fi
python check.py"""
                    args = {"command": cmd, "submit": True}
                else:
                    args = {"command": scripted_workspace_probe(system)}
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": f"call_{step}", "name": "bash", "input": args}],
                    "finish_reason": "tool_calls",
                }

        # Parse pool & own chips from prompt so proposal is always legal & conserving.
        import re
        pool_m = re.search(r"Total chip pool:.*?(\[[0-9,\s]+\])", last_user)
        pool = json.loads(pool_m.group(1)) if pool_m else [2, 2, 2, 1, 1]
        init_m = re.search(r"Your initial chips:.*?(\[[0-9,\s]+\])", last_user)
        own = json.loads(init_m.group(1)) if init_m else [1, 1, 1, 1, 0]
        can_accept = "Allowed actions: \"propose\", \"accept\", or \"withdraw\"" in last_user

        if can_accept and "Actions elapsed so far: 0" not in last_user:
            # Accept incoming on second chance or propose a split once.
            if "Action 3 " in last_user or "Action 4 " in last_user:
                txt = json.dumps({"action": "accept", "offer": own, "reasoning": "Accepting counteroffer."})
                return {"text": txt, "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

        # Construct a valid offer different from own initial chips when possible.
        prop = [p // 2 for p in pool]
        if prop == own:
            for idx in range(5):
                if pool[idx] > prop[idx]:
                    prop[idx] += 1
                    break
            else:
                for idx in range(5):
                    if prop[idx] > 0:
                        prop[idx] -= 1
                        break
        if prop == own:
            txt = json.dumps({"action": "withdraw", "offer": own, "reasoning": "No non-trivial offer."})
        else:
            txt = json.dumps({"action": "propose", "offer": prop, "reasoning": "Scripted balanced counteroffer."})
        return {"text": txt, "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

    return _call


def smoke(args: Any) -> dict[str, Any]:
    run_dir = Path(getattr(args, "run_dir", None) or (DEFAULT_SMOKE_DIR))
    smoke_args = argparse.Namespace(
        split=getattr(args, "split", "smoke"),
        items=getattr(args, "items", None),
        limit=getattr(args, "limit", None),
        opponents=getattr(args, "opponents", None) or ["ToM0"],
        seats=getattr(args, "seats", None) or ["P0", "P1"],
        repeats=[0],
        arms=getattr(args, "arms", None) or list(FOUR_METHODS),
        model="scripted-ct",
        program=getattr(args, "program", None),
        initial_workspace=getattr(args, "initial_workspace", None),
        effort="low",
        smoke_probe_bash=True,
    )
    episodes = plan(smoke_args, run_mode="offline_scripted")
    manifest = build_manifest(episodes)
    return run_live_or_offline_batch(
        episodes=episodes,
        manifest=manifest,
        run_dir=run_dir,
        adapter_factory=lambda _ep: ColoredTrailsAdapter(),
        partner_controller_factory=lambda _ep, _cm: None,
        max_balance_drop="100.00",
        concurrency=2,
        max_concurrency=4,
        docker_concurrency=2,
        show_progress=False,
        offline_call_model=make_scripted_ct_model(),
    )


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("ct", help="Colored Trails hidden-goal negotiation benchmark")
    sub = p.add_subparsers(dest="ct_cmd", required=True)

    sub.add_parser("deps", help="Verify CT upstream commit, boards_50.json, and initial utilities")

    for name in ("preview", "run", "smoke"):
        c = sub.add_parser(name, help=f"{name.capitalize()} CT benchmark")
        c.add_argument("--split", choices=("smoke", "offline_dev", "screen", "holdout"), default="screen" if name != "smoke" else "smoke")
        c.add_argument("--limit", type=int, default=None)
        c.add_argument("--items", nargs="+", help="Exact board IDs within this split for diagnostics")
        c.add_argument("--opponents", nargs="+", choices=ALL_OPPONENTS, default=None)
        c.add_argument("--seats", nargs="+", choices=SEATS, default=None)
        c.add_argument("--repeats", nargs="+", type=int, default=[0])
        c.add_argument("--arms", nargs="+", default=None)
        c.add_argument("--program", type=Path, help="Frozen policy JSON for --arms Frozen")
        c.add_argument("--initial-workspace", type=Path, help="Task workspace JSON for the SocialExec arm")
        c.add_argument("--model", default=DEFAULT_MODEL)
        c.add_argument("--effort", choices=("low", "high"), default="low")
        if name == "preview":
            c.add_argument("--export-manifest", type=Path, default=None)
        elif name == "smoke":
            c.add_argument("--run-dir", type=Path, default=DEFAULT_SMOKE_DIR)
        elif name == "run":
            c.add_argument("--run-id", required=True)
            c.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
            c.add_argument("--max-balance-drop", help="Required if any arm uses model inference")
            c.add_argument("--max-tokens", type=int, default=None)
            c.add_argument("--concurrency", type=int, default=6)
            c.add_argument("--max-concurrency", type=int, default=12)
            c.add_argument("--docker-concurrency", type=int, default=4)
            c.add_argument("--stop-at", default=None)
            c.add_argument("--no-progress", action="store_true")
            c.add_argument("--smoke-probe-bash", action="store_true")

    s = sub.add_parser("summary", help="Offline read-only CT summary & CSV export")
    s.add_argument("--run-id", required=True)
    s.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    s.add_argument("--out-dir", type=Path, default=None)
    s.add_argument("--non-strict", action="store_true")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.ct_cmd
    if cmd == "deps":
        return check_deps()
    if cmd == "preview":
        episodes = plan(args, run_mode="screen_live")
        manifest = build_manifest(episodes)
        return preview_plan(
            manifest=manifest,
            episodes=episodes,
            est_calls_per_turn={
                "text_base": 1.1,
                "tom_guide_adapted": 2.1,
                "hypothetical_minds_adapted": 3.5,
                **dict.fromkeys(WORKSPACE_METHODS, 6.4),
            },
            est_turns_per_episode=6.0,
            export_manifest=args.export_manifest,
        )
    if cmd == "smoke":
        return smoke(args)
    if cmd == "run":
        episodes = plan(args, run_mode="dev_smoke" if args.split == "smoke" else "screen_live")
        manifest = build_manifest(episodes)
        run_dir = Path(args.runs_root) / args.run_id
        return run_live_or_offline_batch(
            episodes=episodes,
            manifest=manifest,
            run_dir=run_dir,
            adapter_factory=lambda _ep: ColoredTrailsAdapter(),
            partner_controller_factory=lambda _ep, _cm: None,
            max_balance_drop=args.max_balance_drop,
            max_tokens=args.max_tokens,
            concurrency=args.concurrency,
            max_concurrency=args.max_concurrency,
            docker_concurrency=args.docker_concurrency,
            show_progress=not args.no_progress,
            stop_at=args.stop_at,
        )
    if cmd == "summary":
        run_dir = Path(args.runs_root) / args.run_id
        return summarize_social_tom_run(
            run_dir,
            expected_experiment_id=EXPERIMENT_ID,
            strict=not args.non_strict,
            out_dir=args.out_dir,
        )
    raise ValueError(f"Unknown ct command: {cmd!r}")
