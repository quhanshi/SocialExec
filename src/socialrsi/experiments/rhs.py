"""Repeated Hide & Seek experiment CLI: deps, preview, smoke, run/resume, diagnose, summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.adapters.benchmarks.rhs import (
    PROTOCOL_VERSION,
    UPSTREAM_COMMIT,
    RepeatedHideSeekAdapter,
    build_frozen_splits,
    load_rhs_seeds,
    tomsup_env_ready,
)
from socialrsi.adapters.benchmarks.rhs.splits import DEFAULT_SPLITS_PATH
from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.agents.social_tom import FOUR_METHODS, WORKSPACE_METHODS, resolve_method_id
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.rhs_probes import run_live_probes, run_offline_diagnostic_on_run
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode,
    build_counterbalanced_episodes,
    build_frozen_manifest,
    preview_plan,
    run_live_or_offline_batch,
    scripted_policy_probe,
    scripted_domain_probe,
)

EXPERIMENT_ID = "workspace/rhs"
DEFAULT_RUNS_ROOT = ROOT / "runs" / "rhs"
DEFAULT_SMOKE_DIR = ROOT / "runs" / "offline_verify" / "rhs_smoke"
SCREEN_OPPONENTS = ("WSLS", "ToM2")
ALL_OPPONENTS = ("WSLS", "ToM1", "ToM2")
ROLES = ("seeker", "hider")


def check_deps() -> dict[str, Any]:
    ok, info = tomsup_env_ready()
    seeds = load_rhs_seeds()
    out = {
        "benchmark": "rhs",
        "ready": ok,
        "upstream_commit": UPSTREAM_COMMIT,
        "tomsup_version": info if ok else None,
        "seeds_count": len(seeds),
        "splits_file": str(DEFAULT_SPLITS_PATH),
    }
    if not ok:
        out["error"] = info
    return out


def plan(args: Any, *, run_mode: str = "screen_live") -> list[SocialTomEpisode]:
    split = getattr(args, "split", "screen")
    if not DEFAULT_SPLITS_PATH.is_file():
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    seeds = list(load_rhs_seeds(split=split))
    limit = getattr(args, "limit", None)
    if limit is not None:
        if limit < 1 or limit > len(seeds):
            raise ValueError(f"--limit must be between 1 and {len(seeds)} for split {split!r}")
        seeds = seeds[:limit]

    opponents = tuple(getattr(args, "opponents", None) or SCREEN_OPPONENTS)
    for opp in opponents:
        if opp not in ALL_OPPONENTS:
            raise ValueError(f"Unsupported RHS opponent {opp!r}")
    roles = tuple(getattr(args, "roles", None) or ROLES)
    repeats = list(getattr(args, "repeats", None) or [0])
    arms = tuple(resolve_method_id(a, benchmark="rhs") for a in (getattr(args, "arms", None) or FOUR_METHODS))

    unit_specs: list[dict[str, Any]] = []
    for s in seeds:
        for role in roles:
            for opp in opponents:
                for rep in repeats:
                    unit_specs.append({
                        "item_id": s.seed_id,
                        "cluster_key": s.seed_id,
                        "evaluated_seat": role,
                        "other_roles": opp,
                        "env_seed": s.env_seed + rep * 1000,
                        "repeat": rep,
                        "opening_sha256": s.opening_sha256(),
                        "payload": {"env_seed": s.env_seed + rep * 1000},
                    })

    return build_counterbalanced_episodes(
        benchmark="rhs",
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
    adapter = RepeatedHideSeekAdapter()
    source_files = [
        Path(__file__),
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "rhs" / "adapter.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "rhs" / "tomsup_bridge.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "rhs" / "tomsup_worker.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "rhs" / "splits.py",
        DEFAULT_SPLITS_PATH,
    ]
    return build_frozen_manifest(
        experiment_id=EXPERIMENT_ID,
        benchmark="rhs",
        protocol_version=PROTOCOL_VERSION,
        upstream_meta={
            "repo": "https://github.com/xhb120633/opponent-modeling",
            "commit": UPSTREAM_COMMIT,
            "paper": "https://arxiv.org/abs/2610.17310",
            "tomsup_version": "1.4.1",
        },
        episodes=episodes,
        source_files=source_files,
        h_prediction_schema=adapter.h_prediction_schema(),
    )


def make_scripted_rhs_model() -> Any:
    """Zero-cost deterministic scripted model covering A/T/H/C in 50-round RHS."""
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
        usage = {"input_tokens": 22, "output_tokens": 10, "reasoning_tokens": 0}
        last_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        t = str(tag or "")
        if "_structured_rhs_" in t:
            return {"text": json.dumps(dict(opponent_pattern="repeat", opponent_next_action=0,
                                          my_best_action=0, final_action=0)), "usage": usage}
        if "_codeact" in t:
            return {"text": "```python\nsubmit({'action': len(obs['history']) % 2})\n```", "usage": usage}

        if "tom_infer" in t:
            return {
                "text": json.dumps({
                    "other_actors": ["opponent"],
                    "inferred_knowledge": "Opponent sees completed round outcomes.",
                    "inferred_intent": "Adapt binary choice to past payoffs.",
                    "expected_next_behavior": "1",
                    "confidence": 0.6,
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
                        {"hyp_id": "H1", "target_actor": "opponent", "summary": "Win-stay lose-shift opponent."},
                        {"hyp_id": "H2", "target_actor": "opponent", "summary": "Recursive ToM opponent."},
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
                        {"hyp_id": "H1", "target_actor": "opponent", "conditioned_on_own_action": None, "predicted_fields": {"opponent_next_action": 1, "opponent_action_1_prob": 0.65}},
                        {"hyp_id": "H2", "target_actor": "opponent", "conditioned_on_own_action": None, "predicted_fields": {"opponent_next_action": 0, "opponent_action_1_prob": 0.35}},
                    ]
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if tools and "_bash" in t:
            if any(tool["name"] == "policy" for tool in tools):
                return scripted_policy_probe(usage, "return {'action': c['round_no'] % 2}")
            base_key = t.rsplit("_bash", 1)[0]
            if bash_state.get(base_key, 0) == 0 and not any(m.get("role") == "assistant" for m in messages):
                bash_state[base_key] = 1
                if any(tool["name"] == "domain" for tool in tools):
                    return scripted_domain_probe(usage, tools)
                # Reuse the same script to verify that inputs refresh between decisions.
                cmd = """cat >probe.py <<'PY'
from w import context as c
rows = c['round_history']
assert len(rows) == c['round_no'] - 1
assert sum(r['my_payoff'] for r in rows) == c['cumulative_payoff']
print('rhs_round', c['round_no'])
PY
python probe.py""" if "Current round: 1 /" in last_user else "python probe.py"
                if "w.new_moves" in system:
                    cmd = cmd.replace("from w import context as c", "from w import c")
                if "from w.trials import" in system:
                    cmd = """python - <<'PY'
from w.trials import c, moves, trials
assert moves == c['round_history']
assert [row for _, replies in trials for row in replies] == moves
print("rhs_round", c['round_no'])
PY"""
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": "call_r0", "name": "bash", "input": {"command": cmd}}],
                    "finish_reason": "tool_calls",
                }
        m = re.search(r"Current round:\s*(\d+)", last_user)
        rno = int(m.group(1)) if m else 1
        act = rno % 2
        return {"text": json.dumps({"action": act, "reasoning": "Scripted alternating parity."}), "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

    return _call


def smoke(args: Any) -> dict[str, Any]:
    run_dir = Path(getattr(args, "run_dir", None) or (DEFAULT_SMOKE_DIR))
    smoke_args = argparse.Namespace(
        split=getattr(args, "split", "smoke"),
        limit=getattr(args, "limit", None),
        opponents=getattr(args, "opponents", None) or ["WSLS"],
        roles=getattr(args, "roles", None) or ["seeker", "hider"],
        repeats=[0],
        arms=getattr(args, "arms", None) or list(FOUR_METHODS),
        model="scripted-rhs",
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
        adapter_factory=lambda _ep: RepeatedHideSeekAdapter(),
        partner_controller_factory=lambda _ep, _cm: None,
        max_balance_drop="100.00",
        concurrency=2,
        max_concurrency=4,
        docker_concurrency=2,
        show_progress=False,
        offline_call_model=make_scripted_rhs_model(),
    )


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("rhs", help="Repeated Hide & Seek opponent modeling benchmark")
    sub = p.add_subparsers(dest="rhs_cmd", required=True)
    sub.add_parser("deps", help="Verify tomsup==1.4.1 venv and seed splits")

    for name in ("preview", "run", "smoke"):
        c = sub.add_parser(name, help=f"{name.capitalize()} RHS benchmark")
        c.add_argument("--split", choices=("smoke", "offline_dev", "screen", "holdout"), default="screen" if name != "smoke" else "smoke")
        c.add_argument("--limit", type=int, default=None)
        c.add_argument("--opponents", nargs="+", choices=ALL_OPPONENTS, default=None)
        c.add_argument("--roles", nargs="+", choices=ROLES, default=None)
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

    s = sub.add_parser("summary", help="Offline read-only RHS summary & CSV export")
    s.add_argument("--run-id", required=True)
    s.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    s.add_argument("--out-dir", type=Path, default=None)
    s.add_argument("--non-strict", action="store_true")

    d = sub.add_parser("diagnose", help="Isolated fixed-history probability diagnostic (offline/read-only on traces)")
    d.add_argument("--run-dir", type=Path, required=True)
    d.add_argument("--rounds", nargs="+", type=int, default=[5, 25, 45])
    d.add_argument("--live", action="store_true", help="Bill isolated model probes (default: references only)")
    d.add_argument("--out-dir", type=Path)
    d.add_argument("--max-balance-drop")
    d.add_argument("--max-tokens", type=int)
    d.add_argument("--arms", nargs="+")
    d.add_argument("--model", default=DEFAULT_MODEL)
    d.add_argument("--effort", choices=("low", "high"), default="low")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.rhs_cmd
    if cmd == "deps":
        return check_deps()
    if cmd == "preview":
        episodes = plan(args, run_mode="screen_live")
        manifest = build_manifest(episodes)
        return preview_plan(
            manifest=manifest,
            episodes=episodes,
            est_calls_per_turn={
                "text_base": 1.05,
                "tom_guide_adapted": 2.05,
                "hypothetical_minds_adapted": 3.2,
                **dict.fromkeys(WORKSPACE_METHODS, 5.5),
            },
            est_turns_per_episode=50.0,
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
            adapter_factory=lambda _ep: RepeatedHideSeekAdapter(),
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
    if cmd == "diagnose":
        return run_live_probes(args) if args.live else run_offline_diagnostic_on_run(args.run_dir, rounds=args.rounds)
    raise ValueError(f"Unknown rhs command: {cmd!r}")
