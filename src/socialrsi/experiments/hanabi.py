"""Hanabi Cross-Play experiment CLI: deps, preview, offline smoke, run/resume, and summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.adapters.benchmarks.hanabi import (
    HLE_DOCKER_IMAGE,
    PARTNERS,
    PROTOCOL_VERSION,
    UPSTREAM_COMMIT,
    HanabiAdapter,
    build_frozen_splits,
    hle_image_id,
    load_hanabi_decks,
)
from socialrsi.adapters.benchmarks.hanabi.splits import DEFAULT_SPLITS_PATH
from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.agents.social_tom import HANABI_FIVE_METHODS, resolve_method_id
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode,
    build_counterbalanced_episodes,
    build_frozen_manifest,
    preview_plan,
    run_live_or_offline_batch,
)

EXPERIMENT_ID = "workspace/hanabi"
DEFAULT_RUNS_ROOT = ROOT / "runs" / "hanabi"
SCREEN_PARTNERS = ("hle_simple", "conservative_safe")
ALL_PARTNERS = tuple(PARTNERS.keys())
SEATS = ("P0", "P1")


def check_deps() -> dict[str, Any]:
    img_id = hle_image_id(HLE_DOCKER_IMAGE)
    decks = load_hanabi_decks()
    out = {
        "benchmark": "hanabi",
        "ready": bool(img_id),
        "upstream_commit": UPSTREAM_COMMIT,
        "hle_docker_image": HLE_DOCKER_IMAGE,
        "hle_docker_image_id": img_id,
        "decks_count": len(decks),
        "splits_file": str(DEFAULT_SPLITS_PATH),
    }
    if not img_id:
        out["error"] = f"Missing HLE Docker image {HLE_DOCKER_IMAGE}. Build from resources/docker/hle_54e7959."
    return out


def plan(args: Any, *, run_mode: str = "screen_live") -> list[SocialTomEpisode]:
    split = getattr(args, "split", "screen")
    if not DEFAULT_SPLITS_PATH.is_file():
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    decks = list(load_hanabi_decks(split=split))
    limit = getattr(args, "limit", None)
    if limit is not None:
        if limit < 1 or limit > len(decks):
            raise ValueError(f"--limit must be between 1 and {len(decks)} for split {split!r}")
        decks = decks[:limit]

    partners = tuple(getattr(args, "partners", None) or SCREEN_PARTNERS)
    for p in partners:
        if p not in ALL_PARTNERS:
            raise ValueError(f"Unsupported Hanabi partner {p!r}")
    seats = tuple(getattr(args, "seats", None) or SEATS)
    repeats = list(getattr(args, "repeats", None) or [0])
    arms = tuple(resolve_method_id(a, benchmark="hanabi") for a in (getattr(args, "arms", None) or HANABI_FIVE_METHODS))

    unit_specs: list[dict[str, Any]] = []
    for d in decks:
        for seat in seats:
            for partner in partners:
                for rep in repeats:
                    unit_specs.append({
                        "item_id": d.deck_id,
                        "cluster_key": d.deck_id,
                        "evaluated_seat": seat,
                        "other_roles": partner,
                        "env_seed": d.deck_seed + rep * 1000,
                        "repeat": rep,
                        "opening_sha256": d.opening_sha256(),
                        "payload": {"deck_seed": d.deck_seed + rep * 1000},
                    })

    return build_counterbalanced_episodes(
        benchmark="hanabi",
        protocol_version=PROTOCOL_VERSION,
        split=split,
        unit_specs=unit_specs,
        arms=arms,
        model=getattr(args, "model", DEFAULT_MODEL),
        effort=getattr(args, "effort", "low"),
        run_mode=run_mode,
        smoke_probe_bash=bool(getattr(args, "smoke_probe_bash", False)),
    )


def build_manifest(episodes: list[SocialTomEpisode]) -> dict[str, Any]:
    adapter = HanabiAdapter()
    source_files = [
        Path(__file__),
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "hanabi" / "adapter.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "hanabi" / "hle_bridge.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "hanabi" / "partners.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "hanabi" / "splits.py",
        DEFAULT_SPLITS_PATH,
    ]
    return build_frozen_manifest(
        experiment_id=EXPERIMENT_ID,
        benchmark="hanabi",
        protocol_version=PROTOCOL_VERSION,
        upstream_meta={
            "repo": "https://github.com/google-deepmind/hanabi-learning-environment",
            "commit": UPSTREAM_COMMIT,
            "hle_docker_image": HLE_DOCKER_IMAGE,
            "hle_docker_image_id": hle_image_id(HLE_DOCKER_IMAGE),
        },
        episodes=episodes,
        source_files=source_files,
        h_prediction_schema=adapter.h_prediction_schema(),
    )


def make_scripted_hanabi_model() -> Any:
    """Zero-cost deterministic scripted model covering A/T/H/C/CAC in Hanabi."""
    bash_state: dict[str, int] = {}

    def _pick_legal(messages: list[dict[str, Any]]) -> dict[str, Any]:
        blob = "\n".join(str(m.get("content") or "") for m in messages)
        m = re.search(r"LEGAL MOVES[^:\n]*:\s*(\[.*?\])\n", blob, re.DOTALL)
        if not m:
            m = re.search(r"Legal moves:\s*(\[.*\])", blob, re.DOTALL)
        moves = json.loads(m.group(1)) if m else [{"action_type": "PLAY", "card_index": 0}]
        for pref in ("REVEAL_COLOR", "REVEAL_RANK", "DISCARD", "PLAY"):
            for mv in moves:
                if mv.get("action_type") == pref:
                    return mv
        return moves[0]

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
        usage = {"input_tokens": 28, "output_tokens": 12, "reasoning_tokens": 0}
        t = str(tag or "")
        if "tom_infer" in t:
            return {
                "text": json.dumps({
                    "other_actors": ["partner"],
                    "inferred_knowledge": "Partner sees my hand and recent fireworks.",
                    "inferred_intent": "Hint playable cards when info tokens allow.",
                    "expected_next_behavior": "REVEAL_COLOR",
                    "confidence": 0.7,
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
                        {"hyp_id": "H1", "target_actor": "partner", "summary": "Partner plays hinted cards immediately (SimpleAgent-like)."},
                        {"hyp_id": "H2", "target_actor": "partner", "summary": "Partner waits for full color+rank confirmation (Conservative)."},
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
                        {"hyp_id": "H1", "target_actor": "partner", "conditioned_on_own_action": None, "predicted_fields": {"partner_next_action_type": "REVEAL_COLOR"}},
                        {"hyp_id": "H2", "target_actor": "partner", "conditioned_on_own_action": None, "predicted_fields": {"partner_next_action_type": "DISCARD"}},
                    ]
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if "cac_interpret" in t:
            return {
                "text": json.dumps({
                    "interpretation": "Follow confirmed hints; avoid blind plays.",
                    "implied_playable_indices": [],
                    "implied_discard_safe": [0],
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if "cac_verify" in t:
            mv = _pick_legal(messages)
            return {
                "text": json.dumps({"verdict": "approve", "reason": "Verified legal.", "action": mv}),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if tools and "_bash" in t:
            base_key = t.split("_bash")[0]
            if bash_state.get(base_key, 0) == 0 and not any(m.get("role") == "assistant" for m in messages):
                bash_state[base_key] = 1
                cmd = "python3 -c \"from w import context; print('round', context.get('round'))\""
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": "call_h0", "name": "bash", "input": {"command": cmd}}],
                    "finish_reason": "tool_calls",
                }
        mv = _pick_legal(messages)
        return {"text": json.dumps(mv), "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

    return _call


def smoke(args: Any) -> dict[str, Any]:
    run_dir = Path(getattr(args, "run_dir", None) or (ROOT / "runs" / "offline_verify" / "hanabi_smoke_v1"))
    smoke_args = argparse.Namespace(
        split=getattr(args, "split", "smoke"),
        limit=getattr(args, "limit", None),
        partners=getattr(args, "partners", None) or ["hle_simple"],
        seats=getattr(args, "seats", None) or ["P0", "P1"],
        repeats=[0],
        arms=getattr(args, "arms", None) or list(HANABI_FIVE_METHODS),
        model="scripted-hanabi",
        effort="low",
        smoke_probe_bash=True,
    )
    episodes = plan(smoke_args, run_mode="offline_scripted")
    manifest = build_manifest(episodes)
    return run_live_or_offline_batch(
        episodes=episodes,
        manifest=manifest,
        run_dir=run_dir,
        adapter_factory=lambda _ep: HanabiAdapter(),
        partner_controller_factory=lambda _ep, _cm: None,
        max_balance_drop="100.00",
        concurrency=2,
        max_concurrency=4,
        docker_concurrency=2,
        show_progress=False,
        offline_call_model=make_scripted_hanabi_model(),
    )


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("hanabi", help="Hanabi Cross-Play benchmark")
    sub = p.add_subparsers(dest="hanabi_cmd", required=True)
    sub.add_parser("deps", help="Verify HLE Docker image and deck splits")

    for name in ("preview", "run", "smoke"):
        c = sub.add_parser(name, help=f"{name.capitalize()} Hanabi benchmark")
        c.add_argument("--split", choices=("smoke", "offline_dev", "screen", "holdout"), default="screen" if name != "smoke" else "smoke")
        c.add_argument("--limit", type=int, default=None)
        c.add_argument("--partners", nargs="+", choices=ALL_PARTNERS, default=None)
        c.add_argument("--seats", nargs="+", choices=SEATS, default=None)
        c.add_argument("--repeats", nargs="+", type=int, default=[0])
        c.add_argument("--arms", nargs="+", default=None)
        c.add_argument("--model", default=DEFAULT_MODEL)
        c.add_argument("--effort", choices=("low", "high"), default="low")
        if name == "preview":
            c.add_argument("--export-manifest", type=Path, default=None)
        elif name == "smoke":
            c.add_argument("--run-dir", type=Path, default=ROOT / "runs" / "offline_verify" / "hanabi_smoke_v1")
        elif name == "run":
            c.add_argument("--run-id", required=True)
            c.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
            c.add_argument("--max-balance-drop", required=True)
            c.add_argument("--max-tokens", type=int, default=None)
            c.add_argument("--concurrency", type=int, default=6)
            c.add_argument("--max-concurrency", type=int, default=12)
            c.add_argument("--docker-concurrency", type=int, default=4)
            c.add_argument("--stop-at", default=None)
            c.add_argument("--no-progress", action="store_true")
            c.add_argument("--smoke-probe-bash", action="store_true")

    s = sub.add_parser("summary", help="Offline read-only Hanabi summary & CSV export")
    s.add_argument("--run-id", required=True)
    s.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    s.add_argument("--out-dir", type=Path, default=None)
    s.add_argument("--non-strict", action="store_true")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.hanabi_cmd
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
                "socialexec_bash_w": 2.5,
                "cac_hanabi": 3.1,
            },
            est_turns_per_episode=22.0,
            availability={"ready": bool(hle_image_id()), "missing": [] if hle_image_id() else [HLE_DOCKER_IMAGE]},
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
            adapter_factory=lambda _ep: HanabiAdapter(),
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
        run_dir = Path(args.run_id) if Path(args.run_id).is_dir() else (Path(args.runs_root) / args.run_id)
        return summarize_social_tom_run(
            run_dir,
            expected_experiment_id=EXPERIMENT_ID,
            strict=not args.non_strict,
            out_dir=args.out_dir,
        )
    raise ValueError(f"Unknown hanabi command: {cmd!r}")
