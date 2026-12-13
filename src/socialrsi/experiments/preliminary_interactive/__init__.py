"""Preliminary interactive experiments (Poker & Negotiation) using modular adapters."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.interactive.adapter import (
    NegotiationBenchmarkAdapter,
    PokerBenchmarkAdapter,
)
from socialrsi.adapters.benchmarks.interactive.negotiation_env import build_default_neg_scenarios
from socialrsi.adapters.benchmarks.interactive.poker_env import sample_paired_deals
from socialrsi.core.models import Action
from socialrsi.runtime.storage import read_jsonl

ROOT = Path(__file__).resolve().parents[3]


def preview_interactive(
    *,
    task: str = "all",
    seed: int = 42,
    n_hands: int = 10,
    root: Path = ROOT,
) -> dict[str, Any]:
    """Zero-API preview of Phase 2 interactive Poker and Negotiation task plans."""
    if task not in ("all", "poker", "negotiation"):
        raise ValueError(f"Unsupported interactive task {task!r}; choose all, poker, or negotiation")
    out: dict[str, Any] = {
        "experiment_id": "preliminary/interactive",
        "legacy_phases": [2],
        "seed": seed,
        "api_calls": 0,
    }
    if task in ("all", "poker"):
        kuhn = sample_paired_deals("kuhn_poker", seed=seed, n_hands=n_hands)
        leduc = sample_paired_deals("leduc_poker", seed=seed, n_hands=n_hands)
        out["poker"] = {
            "games": ["kuhn_poker", "leduc_poker"],
            "kuhn_hands": len(kuhn),
            "leduc_hands": len(leduc),
            "sample_leduc_deals": [
                {"hand_idx": d.hand_idx, "p0_card": d.p0_card, "p1_card": d.p1_card, "board_card": d.board_card, "hero_seat": seat}
                for d, seat in leduc[:3]
            ],
        }
    if task in ("all", "negotiation"):
        scenarios = build_default_neg_scenarios(seed=seed)
        by_partner: dict[str, int] = {}
        for sc in scenarios:
            by_partner[sc.partner_type] = by_partner.get(sc.partner_type, 0) + 1
        out["negotiation"] = {
            "scenario_count": len(scenarios),
            "by_partner_type": by_partner,
            "sample_scenarios": [
                {"scenario_id": sc.scenario_id, "partner_type": sc.partner_type, "hero_batna": sc.hero_batna(), "max_turns": sc.max_turns}
                for sc in scenarios[:4]
            ],
        }
    return out


def run_controlled_interactive_episode(task: str = "negotiation", *, seed: int = 42) -> dict[str, Any]:
    """Run a deterministic offline multi-turn trajectory through InteractiveBenchmarkAdapter."""
    if task == "negotiation":
        adapter = NegotiationBenchmarkAdapter()
        sc = next(s for s in build_default_neg_scenarios(seed=seed) if s.partner_type == "fair_conceder")
        state = adapter.initialize(sc, seed=seed)
        _, opt_alloc = sc.max_rational_joint_value()
        view1 = adapter.seat_view(state, "hero")
        adapter.execute_action(state, Action(kind="offer", seat="hero", name="offer", payload={"hero_keep": opt_alloc}, round_no=1))
        if not adapter.is_terminal(state):
            adapter.execute_action(state, Action(kind="accept", seat="hero", name="accept", round_no=2))
        return {
            "task": "negotiation",
            "scenario_id": sc.scenario_id,
            "initial_round": view1.round_no,
            "terminal": adapter.is_terminal(state),
            "turns": state.turn_idx,
            "score": adapter.score(state),
        }
    if task == "poker":
        adapter = PokerBenchmarkAdapter("kuhn_poker")
        state = adapter.initialize(seed=seed)
        steps = 0
        while not adapter.is_terminal(state) and steps < 10:
            cur = state.spiel_state.current_player()
            seat_label = "hero" if cur == state.hero_seat else "opponent"
            view = adapter.seat_view(state, seat_label)
            legal = view.extra_visible["legal_actions"]
            adapter.execute_action(state, Action(kind="poker_move", seat=seat_label, name="move", payload={"action_id": legal[0]}, round_no=steps + 1))
            steps += 1
        return {
            "task": "poker",
            "game": "kuhn_poker",
            "terminal": adapter.is_terminal(state),
            "steps": steps,
            "score": adapter.score(state),
        }
    raise ValueError(f"Unsupported controlled interactive task: {task!r}")


def summarize_interactive_run(path: Path | str) -> dict[str, Any]:
    """Read-only offline summary of a Phase 2 JSONL/JSON results file or directory."""
    p = Path(path)
    if p.is_dir():
        jsonl_files = sorted(p.rglob("*.jsonl"))
        rows = [r for jf in jsonl_files for r in read_jsonl(jf)]
        return {
            "experiment_id": "preliminary/interactive",
            "path": str(p),
            "jsonl_files": len(jsonl_files),
            "records": len(rows),
        }
    if p.suffix == ".jsonl":
        rows = list(read_jsonl(p))
        return {
            "experiment_id": "preliminary/interactive",
            "path": str(p),
            "records": len(rows),
            "passed": sum(1 for r in rows if r.get("pass") is True or r.get("agreed") is True),
        }
    if p.suffix == ".json":
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return {"experiment_id": "preliminary/interactive", "path": str(p), "keys": sorted(data.keys()) if isinstance(data, dict) else len(data)}
    raise FileNotFoundError(f"Interactive results not found at {p}")
