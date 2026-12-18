"""CRAFT experiment CLI: deps, preview, offline smoke, run/resume, and summary."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.adapters.benchmarks.craft import (
    PROTOCOL_MAIN,
    UPSTREAM_COMMIT,
    CraftAdapter,
    build_frozen_splits,
    load_craft_structures,
)
from socialrsi.adapters.benchmarks.craft.splits import DEFAULT_SPLITS_PATH
from socialrsi.adapters.benchmarks.craft.upstream import DATASET_20_PATH, verify_upstream_checkout
from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.agents.social_tom import FOUR_METHODS, resolve_method_id
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.core.models import Action
from socialrsi.experiments.resources import ROOT
from socialrsi.experiments.social_tom_suite import (
    SocialTomEpisode,
    build_counterbalanced_episodes,
    build_frozen_manifest,
    preview_plan,
    run_live_or_offline_batch,
)

EXPERIMENT_ID = "workspace/craft"
DEFAULT_RUNS_ROOT = ROOT / "runs" / "craft"
SEATS = ("D1", "D2", "D3")


def check_deps() -> dict[str, Any]:
    try:
        head = verify_upstream_checkout()
        items = load_craft_structures()
        counts = {c: sum(1 for x in items if x.complexity == c) for c in ("simple", "medium", "complex")}
        return {
            "benchmark": "craft",
            "ready": True,
            "upstream_commit": head,
            "expected_commit": UPSTREAM_COMMIT,
            "structures_count": len(items),
            "complexity_counts": counts,
            "splits_file": str(DEFAULT_SPLITS_PATH),
        }
    except Exception as exc:
        return {"benchmark": "craft", "ready": False, "error": f"{type(exc).__name__}: {exc}"}


def plan(args: Any, *, run_mode: str = "screen_live") -> list[SocialTomEpisode]:
    split = getattr(args, "split", "screen")
    if not DEFAULT_SPLITS_PATH.is_file():
        build_frozen_splits(DEFAULT_SPLITS_PATH)
    items = list(load_craft_structures(split=split))
    limit = getattr(args, "limit", None)
    if limit is not None:
        if limit < 1 or limit > len(items):
            raise ValueError(f"--limit must be between 1 and {len(items)} for split {split!r}")
        items = items[:limit]

    seats = tuple(getattr(args, "seats", None) or SEATS)
    repeats = list(getattr(args, "repeats", None) or [0])
    arms = tuple(resolve_method_id(a, benchmark="craft") for a in (getattr(args, "arms", None) or FOUR_METHODS))

    unit_specs: list[dict[str, Any]] = []
    for item in items:
        for seat in seats:
            for rep in repeats:
                unit_specs.append({
                    "item_id": item.structure_id,
                    "cluster_key": item.structure_id,
                    "evaluated_seat": seat,
                    "other_roles": "fixed_model_team",
                    "env_seed": item.structure_index * 100 + rep,
                    "repeat": rep,
                    "opening_sha256": item.opening_sha256(),
                    "payload": {"complexity": item.complexity},
                })

    return build_counterbalanced_episodes(
        benchmark="craft",
        protocol_version=PROTOCOL_MAIN,
        split=split,
        unit_specs=unit_specs,
        arms=arms,
        model=getattr(args, "model", DEFAULT_MODEL),
        effort=getattr(args, "effort", "low"),
        run_mode=run_mode,
        smoke_probe_bash=bool(getattr(args, "smoke_probe_bash", False)),
    )


def build_manifest(episodes: list[SocialTomEpisode]) -> dict[str, Any]:
    adapter = CraftAdapter()
    source_files = [
        Path(__file__),
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "craft" / "adapter.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "craft" / "splits.py",
        ROOT / "src" / "socialrsi" / "adapters" / "benchmarks" / "craft" / "upstream.py",
        DATASET_20_PATH,
        DEFAULT_SPLITS_PATH,
    ]
    return build_frozen_manifest(
        experiment_id=EXPERIMENT_ID,
        benchmark="craft",
        protocol_version=PROTOCOL_MAIN,
        upstream_meta={
            "repo": "https://github.com/csu-signal/CRAFT",
            "commit": UPSTREAM_COMMIT,
            "paper": "https://arxiv.org/abs/2603.25268",
        },
        episodes=episodes,
        source_files=source_files,
        h_prediction_schema=adapter.h_prediction_schema(),
    )


class CraftPartnerController:
    """Calls frozen model (or scripted model) for the other 2 Directors and Builder."""

    def __init__(self, call_model: Any, model: str, effort: str, record_key: str) -> None:
        self.call_model = call_model
        self.model = model
        self.effort = effort
        self.record_key = record_key
        self.call_records: list[dict[str, Any]] = []
        self._input_tokens = 0
        self._output_tokens = 0
        self._reasoning_tokens = 0
        self._model_calls = 0
        self._cost_usd = 0.0

    def __call__(self, state: Any, seat_name: str) -> Action:
        adapter = CraftAdapter(state.protocol_version)
        sys_p, msgs = adapter.render_turn_prompt(state, seat_name)
        tag = f"{self.record_key}/partner_{seat_name}_r{state.round_no}"
        resp = self.call_model(
            self.model, sys_p, msgs, tools=None,
            reasoning_effort=self.effort, max_tokens=2048,
            _role="partner", tag=tag,
        )
        usage = dict(resp.get("usage") or {})
        self._input_tokens += int(usage.get("input_tokens") or 0)
        self._output_tokens += int(usage.get("output_tokens") or 0)
        self._reasoning_tokens += int(usage.get("reasoning_tokens") or 0)
        self._model_calls += 1
        self._cost_usd += float(resp.get("cost_usd") or 0.0)
        self.call_records.append({"seat": seat_name, "round": state.round_no, "usage": usage, "tag": tag})

        raw = str(resp.get("text") or "")
        act, err, _cat = adapter.parse_action(state, seat_name, raw)
        if act is not None:
            return act
        # Safe deterministic fallback if a non-evaluated partner fails formatting.
        if seat_name == "Builder":
            cands = adapter.seat_view(state, "Builder").extra_visible["oracle_moves"]
            if cands:
                return Action(kind="craft_build", seat="Builder", name=cands[0]["action"], payload=dict(cands[0]))
            return Action(kind="craft_build", seat="Builder", name="clarify", payload={"action": "clarify", "clarification": f"Clarify ({err})"})
        return Action(kind="message", seat=seat_name, name="director_message", payload={"message": f"{seat_name} check layer next."})

    def usage_totals(self) -> dict[str, Any]:
        return {
            "input_tokens": self._input_tokens,
            "output_tokens": self._output_tokens,
            "reasoning_tokens": self._reasoning_tokens,
            "model_calls": self._model_calls,
            "cost_usd": self._cost_usd,
        }


def make_scripted_craft_model() -> Any:
    """Zero-cost deterministic scripted model covering Directors, Builder, and A/T/H/C."""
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
        usage = {"input_tokens": 30, "output_tokens": 14, "reasoning_tokens": 0}
        last_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        t = str(tag or "")

        if "tom_infer" in t:
            return {
                "text": json.dumps({
                    "other_actors": ["D1", "D2", "D3", "Builder"],
                    "inferred_knowledge": "Other directors see different walls; Builder only sees current round messages.",
                    "inferred_intent": "Builder selects matching oracle candidate.",
                    "expected_next_behavior": "place",
                    "confidence": 0.75,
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
                        {"hyp_id": "H1", "target_actor": "Builder", "summary": "Builder places candidate blocks matching majority director wall cues."},
                        {"hyp_id": "H2", "target_actor": "Builder", "summary": "Builder clarifies when cues conflict."},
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
                        {"hyp_id": "H1", "target_actor": "Builder", "conditioned_on_own_action": None, "predicted_fields": {"builder_next_action": "place"}},
                        {"hyp_id": "H2", "target_actor": "Builder", "conditioned_on_own_action": None, "predicted_fields": {"builder_next_action": "clarify"}},
                    ]
                }),
                "usage": usage,
                "cost_usd": 0.0,
                "tool_calls": [],
                "finish_reason": "stop",
            }
        if tools and "_bash" in t:
            base_key = t.split("_bash")[0]
            if bash_state.get(base_key, 0) == 0 and not any(m.get("role") == "assistant" for m in messages):
                bash_state[base_key] = 1
                cmd = "python3 -c \"from w import context; print('craft_round', context.get('round'))\""
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": "call_c0", "name": "bash", "input": {"command": cmd}}],
                    "finish_reason": "tool_calls",
                }

        # Builder response if prompt is Builder role.
        if "CANDIDATE MOVES" in last_user or "Builder in CRAFT" in system:
            m = re.search(r"^\s*(PLACE\s+.*|REMOVE\s+.*)$", last_user, re.MULTILINE)
            if m:
                line = m.group(1).strip()
                mp = re.match(r"PLACE\s+(\S+)\s+at\s+(\(\d,\d\))\s+layer\s+(\d+)(?:\s+spanning to\s+(\(\d,\d\)))?", line)
                if mp:
                    blk, pos, lay, span = mp.groups()
                    if span:
                        txt = f"PLACE:{blk}:{pos}:{lay}:{span}:CONFIRM:Scripted oracle match."
                    else:
                        txt = f"PLACE:{blk}:{pos}:{lay}:CONFIRM:Scripted oracle match."
                    return {"text": txt, "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}
                mr = re.match(r"REMOVE\s+from\s+(\(\d,\d\))\s+layer\s+(\d+)(?:\s+spanning to\s+(\(\d,\d\)))?", line)
                if mr:
                    pos, lay, span = mr.groups()
                    txt = f"REMOVE:{pos}:{lay}:{span}:CONFIRM:Scripted remove." if span else f"REMOVE:{pos}:{lay}:CONFIRM:Scripted remove."
                    return {"text": txt, "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}
            return {"text": "CLARIFY:Please specify which block on the bottom layer.", "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

        # Director response: extract first non-none cell in target view row_0..row_2.
        tv_m = re.search(r"YOUR PRIVATE TARGET VIEW.*?:\n(\{.*?\})\n", last_user, re.DOTALL)
        if tv_m:
            tv = json.loads(tv_m.group(1))
            for layer_name, label in (("row_0", "bottom layer"), ("row_1", "middle layer"), ("row_2", "top layer")):
                for pos_idx, cell in enumerate(tv.get(layer_name, [])):
                    if cell.get("color") != "none":
                        side = ("left", "middle", "right")[pos_idx]
                        sz = "large" if cell.get("size") == 2 else "small"
                        return {
                            "text": f"<message>On my side, place a {sz} {cell['color']} block at the {side} of the {label}.</message>",
                            "usage": usage,
                            "cost_usd": 0.0,
                            "tool_calls": [],
                            "finish_reason": "stop",
                        }
        return {"text": "<message>Place the next needed block on my side.</message>", "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

    return _call


def smoke(args: Any) -> dict[str, Any]:
    run_dir = Path(getattr(args, "run_dir", None) or (ROOT / "runs" / "offline_verify" / "craft_smoke_v1"))
    smoke_args = argparse.Namespace(
        split=getattr(args, "split", "smoke"),
        limit=getattr(args, "limit", None),
        seats=getattr(args, "seats", None) or ["D1"],
        repeats=[0],
        arms=getattr(args, "arms", None) or list(FOUR_METHODS),
        model="scripted-craft",
        effort="low",
        smoke_probe_bash=True,
    )
    episodes = plan(smoke_args, run_mode="offline_scripted")
    manifest = build_manifest(episodes)
    scripted = make_scripted_craft_model()
    return run_live_or_offline_batch(
        episodes=episodes,
        manifest=manifest,
        run_dir=run_dir,
        adapter_factory=lambda _ep: CraftAdapter(PROTOCOL_MAIN),
        partner_controller_factory=lambda ep, cm: CraftPartnerController(cm, ep.model, ep.effort, ep.record_key),
        max_balance_drop="100.00",
        concurrency=2,
        max_concurrency=4,
        docker_concurrency=2,
        show_progress=False,
        offline_call_model=scripted,
    )


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("craft", help="CRAFT multi-perspective collaborative building benchmark")
    sub = p.add_subparsers(dest="craft_cmd", required=True)
    sub.add_parser("deps", help="Verify CRAFT upstream commit and 20-structure distribution")

    for name in ("preview", "run", "smoke"):
        c = sub.add_parser(name, help=f"{name.capitalize()} CRAFT benchmark")
        c.add_argument("--split", choices=("smoke", "offline_dev", "screen", "holdout"), default="screen" if name != "smoke" else "smoke")
        c.add_argument("--limit", type=int, default=None)
        c.add_argument("--seats", nargs="+", choices=SEATS, default=None)
        c.add_argument("--repeats", nargs="+", type=int, default=[0])
        c.add_argument("--arms", nargs="+", default=None)
        c.add_argument("--model", default=DEFAULT_MODEL)
        c.add_argument("--effort", choices=("low", "high"), default="low")
        if name == "preview":
            c.add_argument("--export-manifest", type=Path, default=None)
        elif name == "smoke":
            c.add_argument("--run-dir", type=Path, default=ROOT / "runs" / "offline_verify" / "craft_smoke_v1")
        elif name == "run":
            c.add_argument("--run-id", required=True)
            c.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
            c.add_argument("--max-balance-drop", required=True)
            c.add_argument("--max-tokens", type=int, default=None)
            c.add_argument("--concurrency", type=int, default=4)
            c.add_argument("--max-concurrency", type=int, default=8)
            c.add_argument("--docker-concurrency", type=int, default=4)
            c.add_argument("--stop-at", default=None)
            c.add_argument("--no-progress", action="store_true")
            c.add_argument("--smoke-probe-bash", action="store_true")

    s = sub.add_parser("summary", help="Offline read-only CRAFT summary & CSV export")
    s.add_argument("--run-id", required=True)
    s.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    s.add_argument("--out-dir", type=Path, default=None)
    s.add_argument("--non-strict", action="store_true")


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    cmd = args.craft_cmd
    if cmd == "deps":
        return check_deps()
    if cmd == "preview":
        episodes = plan(args, run_mode="screen_live")
        manifest = build_manifest(episodes)
        return preview_plan(
            manifest=manifest,
            episodes=episodes,
            est_calls_per_turn={
                "text_base": 4.0,
                "tom_guide_adapted": 5.0,
                "hypothetical_minds_adapted": 6.5,
                "socialexec_bash_w": 5.5,
            },
            est_turns_per_episode=16.0,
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
            adapter_factory=lambda _ep: CraftAdapter(PROTOCOL_MAIN),
            partner_controller_factory=lambda ep, cm: CraftPartnerController(cm, ep.model, ep.effort, ep.record_key),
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
    raise ValueError(f"Unknown craft command: {cmd!r}")
