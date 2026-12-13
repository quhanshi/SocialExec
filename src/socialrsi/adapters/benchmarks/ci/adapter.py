"""InteractiveBenchmarkAdapter implementation for Collaborative Intelligence (CI)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.ci.loader import ROOT, load_source
from socialrsi.adapters.benchmarks.ci.scoring import classify_ci_outcome, extract_joint_score
from socialrsi.core.models import Action, SeatView


@dataclass
class CIEpisodeState:
    """In-memory adapter handle wrapping a loaded CI scenario and optional transcript."""

    scenario_path: str
    episode_meta: dict[str, Any]
    record: dict[str, Any]
    seed: int = 0
    transcript: dict[str, Any] | None = None


class CIBenchmarkAdapter:
    """Adapter exposing CI lifecycle through the InteractiveBenchmarkAdapter contract.

    The pinned upstream CI harness owns the official execution loop
    (``owns_episode_loop = True``); this adapter exposes strictly seat-visible
    observations without leaking judge fields, hidden triggers, or other seats'
    private facts.
    """

    name: str = "collaborative_intelligence"
    owns_episode_loop: bool = True

    def __init__(self, root: Path = ROOT) -> None:
        self.root = Path(root)

    def initialize(self, scenario_ref: Any, *, seed: int = 0) -> CIEpisodeState:
        path = scenario_ref.path if hasattr(scenario_ref, "path") else str(scenario_ref)
        ep_meta, rec = load_source(self.root, path)
        return CIEpisodeState(scenario_path=path, episode_meta=ep_meta, record=rec, seed=seed)

    def seat_view(self, state: CIEpisodeState, seat_name: str) -> SeatView:
        transcript = state.transcript or {}
        messages = tuple(
            {"round": m.get("round"), "seat": m.get("seat"), "text": m.get("text")}
            for m in (transcript.get("messages") or [])
            if m.get("text")
        )
        max_rounds = int((state.episode_meta.get("protocol") or {}).get("max_rounds") or 1)
        round_no = int(transcript.get("rounds_run") or 0)
        return SeatView(
            seat_name=seat_name,
            round_no=round_no,
            max_rounds=max_rounds,
            visible_messages=messages,
            extra_visible={"environment": state.episode_meta.get("environment")},
        )

    def execute_action(self, state: CIEpisodeState, action: Action) -> CIEpisodeState:
        raise NotImplementedError(
            "CI owns the official episode loop; invoke via episode_scope and pinned collab_intel.harness.episode.run_episode."
        )

    def is_terminal(self, state: CIEpisodeState) -> bool:
        return state.transcript is not None and bool(state.transcript.get("ended"))

    def score(self, state: CIEpisodeState) -> dict[str, Any]:
        raw = (state.transcript or {}).get("score") or {}
        j_ach, j_max = extract_joint_score(raw)
        return {
            "pass": raw.get("pass"),
            "outcome_category": classify_ci_outcome(raw),
            "raw_outcome": raw.get("outcome"),
            "joint_achieved": j_ach,
            "joint_max": j_max,
            "score_raw": raw,
        }
