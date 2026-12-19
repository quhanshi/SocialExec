"""EnactToM Standard experiment CLI: deps, preview, smoke, run/resume, summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.enact import (
    DATASET_COMMIT,
    PROTOCOL_VERSION,
    UPSTREAM_CODE_COMMIT,
    EnactToMAdapter,
    build_frozen_splits,
    load_enact_splits,
    load_standard_catalog,
    probe_enact_environment,
)
from socialrsi.adapters.benchmarks.enact.splits import DEFAULT_SPLITS_PATH
from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.agents.social_tom import FOUR_METHODS, resolve_method_id
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode,
    build_counterbalanced_episodes,
    build_frozen_manifest,
    preview_plan,
    run_live_or_offline_batch,
)

EXPERIMENT_ID = "workspace/enact"
DEFAULT_RUNS_ROOT = ROOT / "runs" / "enact"


def check_deps() -> dict[str, Any]:
    probe = probe_enact_environment()
    if not DEFAULT_SPLITS_PATH.is_file() and probe.get("dataset_present"):
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    catalog = load_standard_catalog(two_agent_only=False) if probe.get("dataset_present") else []
    two_agent = [r for r in catalog if r.num_agents == 2]
    coop_2 = sum(1 for r in two_agent if r.category == "cooperative")
    mixed_2 = sum(1 for r in two_agent if r.category == "mixed")
    probe["standard_total_tasks"] = len(catalog)
    probe["two_agent_tasks"] = {"total": len(two_agent), "cooperative": coop_2, "mixed": mixed_2}
    probe["splits_file"] = str(DEFAULT_SPLITS_PATH)
    return probe


def plan(args: Any, *, run_mode: str = "screen_live") -> list[SocialTomEpisode]:
    split = getattr(args, "split", "screen")
    if not DEFAULT_SPLITS_PATH.is_file():
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    items = list(load_enact_splits(split=split))
    limit = getattr(args, "limit", None)
    if limit is not None:
        if limit < 1 or limit > len(items):
            raise ValueError(f"--limit must be between 1 and {len(items)} for split {split!r}")
        items = items[:limit]

    arms = tuple(resolve_method_id(a, benchmark="enact") for a in (getattr(args, "arms", None) or FOUR_METHODS))
    unit_specs: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        unit_specs.append({
            "item_id": entry.task_id,
            "cluster_key": f"{entry.category}:{entry.scene_id}",
            "evaluated_seat": entry.evaluated_seat,
            "other_roles": f"{entry.category}_2agent",
            "env_seed": 2600 + idx,
            "repeat": 0,
            "opening_sha256": entry.opening_sha256,
            "payload": {"category": entry.category, "scene_id": entry.scene_id},
        })

    return build_counterbalanced_episodes(
        benchmark="enact",
        protocol_version=PROTOCOL_VERSION,
        split=split,
        unit_specs=unit_specs,
        arms=arms,
        model=getattr(args, "model", DEFAULT_MODEL),
        effort=getattr(args, "effort", "low"),
        run_mode=run_mode,
        smoke_probe_bash=bool(getattr(args, "smoke_probe_bash", False)),
    )


def manifest_for(episodes: list[SocialTomEpisode]) -> dict[str, Any]:
    return build_frozen_manifest(
        experiment_id=EXPERIMENT_ID,
        benchmark="enact",
        protocol_version=PROTOCOL_VERSION,
        upstream_meta={
            "upstream_code_commit": UPSTREAM_CODE_COMMIT,
            "dataset_commit": DATASET_COMMIT,
        },
        episodes=episodes,
        source_files=[
            Path(__file__),
            ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "enact" / "probe.py",
            ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "enact" / "catalog.py",
            ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "enact" / "adapter.py",
            ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "enact" / "splits.py",
            DEFAULT_SPLITS_PATH,
        ],
        h_prediction_schema=EnactToMAdapter().h_prediction_schema(),
    )


class EnactController:
    """Keep partner, perception and post-game probe traffic in the host request journal."""

    def __init__(self, episode, call_model):
        self.episode = episode
        self.call_model = call_model
        self.call_records = []

    def _ask(self, seat, kind, system, messages):
        if len(self.call_records) >= 100:
            raise RuntimeError("Enact partner and auxiliary request limit reached")
        role = "partner" if kind == "decision" else f"enact_{kind}"
        tag = f"{self.episode.record_key}/{role}/{seat}/{len(self.call_records)}"
        result = self.call_model(self.episode.model, system, messages, tools=None, tag=tag, _role=role,
                                 reasoning_effort=self.episode.effort,
                                 max_tokens=self.episode.budget_policy.max_tokens_per_call)
        self.call_records.append({"tag": tag, "seat": seat, "kind": kind, "usage": result.get("usage") or {},
                                  "cost_usd": float(result.get("cost_usd") or 0)})
        return str(result.get("text") or "")

    def decide(self, adapter, state, seat):
        raw = self._ask(seat, "decision", *adapter.render_turn_prompt(state, seat))
        act, err, _ = adapter.parse_action(state, seat, raw)
        self.call_records[-1]["parse_error"] = err
        return act or adapter.fallback_action(state, seat, err)

    def auxiliary(self, req):
        return self._ask(req["seat"], req["kind"], "Answer only the supplied native environment query.",
                         [{"role": "user", "content": req["prompt"]}])

    def usage_totals(self):
        return {"model_calls": len(self.call_records), "cost_usd": sum(r["cost_usd"] for r in self.call_records),
                **{k: sum(int(r["usage"].get(k) or 0) for r in self.call_records)
                   for k in ("input_tokens", "output_tokens", "reasoning_tokens")}}


def scripted_enact(model, system, messages, *, tag="", _role="", **kwargs):
    # Transport and scoring smoke only. Never replay a golden answer.
    obj = {"action": "Wait[]"}
    if _role == "enact_probe":
        obj = {"answers": []}
    elif _role == "enact_perception":
        obj = {"result": "unknown"}
    elif tag.endswith(("hm_init", "hm_revise")):
        obj = {"hypotheses": [{"hyp_id": "H1", "target_actor": "partner", "summary": "Sends a message"},
                              {"hyp_id": "H2", "target_actor": "partner", "summary": "Stays silent"}]}
    elif tag.endswith("hm_predict"):
        obj = {"predictions": [{"hyp_id": h, "predicted_fields": {"message_received": h == "H1"}}
                               for h in ("H1", "H2")]}
    elif "Stage 1 Task" in str(messages[-1]):
        obj = {"inferred_intent": "unknown", "expected_next_behavior": "Wait"}
    return {"text": json.dumps(obj), "usage": {"input_tokens": 18, "output_tokens": 8, "reasoning_tokens": 0}, "tool_calls": []}


def run_batch(args: Any) -> dict[str, Any]:
    probe = probe_enact_environment()
    if not probe.get("level2_ready"):
        return {
            "status": "blocked_missing_wsl_habitat_assets",
            "level1_ready": probe.get("level1_ready"),
            "level2_ready": False,
            "missing_items": probe.get("missing_items"),
            "recovery_command_wsl": probe.get("recovery_command_wsl"),
        }
    offline = args.subcommand == "smoke"
    if offline:
        args = argparse.Namespace(**{**vars(args), "model": "scripted-enact"})
    run_mode = "offline_scripted" if offline else ("dev_smoke" if args.split == "smoke" else "screen_live")
    episodes = plan(args, run_mode=run_mode)
    manifest = manifest_for(episodes)
    runs_root = Path(args.runs_root) if getattr(args, "runs_root", None) else DEFAULT_RUNS_ROOT
    run_dir = Path(args.run_dir) if getattr(args, "run_dir", None) else (runs_root / args.run_id)
    adapter = EnactToMAdapter()
    return run_live_or_offline_batch(
        run_dir=run_dir,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=EnactController,
        offline_call_model=scripted_enact if offline else None,
        max_balance_drop=getattr(args, "max_balance_drop", None),
        max_tokens=getattr(args, "max_tokens", None),
        concurrency=getattr(args, "concurrency", 2),
        max_concurrency=getattr(args, "max_concurrency", 4),
        docker_concurrency=getattr(args, "docker_concurrency", 2),
        stop_at=getattr(args, "stop_at", None),
        show_progress=not bool(getattr(args, "no_progress", False)),
    )


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("enact", help="EnactToM Standard benchmark (Level 1 probe/catalog + Level 2/3 WSL Habitat)")
    sub = p.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("deps", help="Probe EnactToM Level 1 catalog & WSL Level 2/3 Habitat assets")

    p_prev = sub.add_parser("preview", help="Preview zero-cost EnactToM Standard screening schedule")
    p_prev.add_argument("--split", default="screen", choices=["smoke", "offline_dev", "screen", "holdout"])
    p_prev.add_argument("--limit", type=int)
    p_prev.add_argument("--arms", nargs="+")
    p_prev.add_argument("--model", default=DEFAULT_MODEL)
    p_prev.add_argument("--effort", choices=["low", "high"], default="low")
    p_prev.add_argument("--export-manifest", type=Path, default=None)

    for cmd in ("smoke", "run"):
        pr = sub.add_parser(cmd, help="Scripted Habitat smoke" if cmd == "smoke" else "Paid Habitat run")
        pr.add_argument("--run-id", required=(cmd == "run"), default=f"enact_{cmd}")
        pr.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
        pr.add_argument("--run-dir", type=Path, default=None)
        pr.add_argument("--split", default="smoke" if cmd == "smoke" else "screen", choices=["smoke", "offline_dev", "screen", "holdout"])
        pr.add_argument("--limit", type=int)
        pr.add_argument("--arms", nargs="+")
        pr.add_argument("--model", default=DEFAULT_MODEL)
        pr.add_argument("--effort", choices=["low", "high"], default="low")
        pr.add_argument("--concurrency", type=int, default=2)
        pr.add_argument("--max-concurrency", type=int, default=4)
        pr.add_argument("--docker-concurrency", type=int, default=2)
        pr.add_argument("--max-balance-drop", required=(cmd == "run"), default=None)
        pr.add_argument("--max-tokens", type=int, default=None)
        pr.add_argument("--stop-at", default=None)
        pr.add_argument("--no-progress", action="store_true")
        pr.add_argument("--smoke-probe-bash", action="store_true")

    ps = sub.add_parser("summary", help="Summarize and audit EnactToM run artifacts")
    ps.add_argument("--run-id", required=True)
    ps.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    ps.add_argument("--run-dir", type=Path, default=None)
    ps.add_argument("--out-dir", type=Path, default=None)
    ps.add_argument("--non-strict", action="store_true")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.subcommand == "deps":
        return check_deps()
    if args.subcommand == "preview":
        eps = plan(args)
        probe = probe_enact_environment()
        avail = {
            "ready": bool(probe.get("level2_ready")),
            "level1_ready": bool(probe.get("level1_ready")),
            "missing": list(probe.get("missing_items") or []),
        }
        return preview_plan(
            manifest=manifest_for(eps),
            episodes=eps,
            est_calls_per_turn={
                "text_base": 1.0,
                "tom_guide_adapted": 2.0,
                "hypothetical_minds_adapted": 2.0,
                "socialexec_bash_w": 2.0,
            },
            est_turns_per_episode=15.0,
            availability=avail,
            export_manifest=getattr(args, "export_manifest", None),
        )
    if args.subcommand in ("smoke", "run"):
        return run_batch(args)
    if args.subcommand == "summary":
        runs_root = Path(args.runs_root) if getattr(args, "runs_root", None) else DEFAULT_RUNS_ROOT
        run_dir = Path(args.run_dir) if getattr(args, "run_dir", None) else (runs_root / args.run_id)
        out_dir = Path(args.out_dir) if getattr(args, "out_dir", None) else None
        return summarize_social_tom_run(
            run_dir,
            expected_experiment_id=EXPERIMENT_ID,
            strict=not bool(getattr(args, "non_strict", False)),
            out_dir=out_dir,
        )
    raise ValueError(f"Unknown enact subcommand: {args.subcommand}")


__all__ = [
    "EXPERIMENT_ID",
    "add_parser",
    "check_deps",
    "dispatch",
    "manifest_for",
    "plan",
    "run_batch",
]
