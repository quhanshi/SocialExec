"""Opt-in evaluated-seat baselines. Keep opponent names and method IDs separate."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path


@dataclass(frozen=True)
class Baseline:
    alias: str
    tasks: tuple[str, ...]
    calls: float  # planning estimate, zero means no gateway in play
    source: str
    mechanism: str


CORE = ("ct", "rhs", "hanabi")
CT = ("ct",)
RHS = ("rhs",)
HANABI = ("hanabi",)
SPARKS = "Sparks of Cooperative Reasoning, ICML 2026, arXiv:2601.18077"
CANAAN = "Canaan et al., arXiv:2004.13291, local HLE port of dde3edb"
BASELINES = {
    "codeact": Baseline("CodeAct", CORE, 2.5, "CodeAct, ICML 2024",
                        "Per-turn Python REPL with native actions and execution feedback, no domain library."),
    "codeact_memory": Baseline("CodeActMemory", CORE, 2.5, "CodeAct, episode-memory ablation",
                               "Same REPL, retaining Python state until episode end."),
    "notes_only": Baseline("Notes", CORE, 1.1, "Local memory control",
                           "One private textual note carried to the next turn, no code."),
    "k_level_ct": Baseline("KR", CT, 2.1, "K-Level Reasoning, NAACL 2025, depth 2",
                           "Predict from the other seat's public information, then choose with own goal."),
    "structured_rhs": Baseline("Structured", RHS, 1.1, "Xie et al., arXiv:2610.17310, C.3",
                               "Strategy estimate, prediction, role response, final choice. No opponent ID."),
    "sherlock_hanabi": Baseline("Sherlock", HANABI, 1.1, SPARKS,
                                "Explicit clue constraints and probability-guided move scoring, 2p HLE."),
    "mycroft_hanabi": Baseline("Mycroft", HANABI, 1.1, SPARKS,
                               "Multi-turn conversation and card memory without precomputed plausible sets."),
    "frozen_policy": Baseline("Frozen", CORE, 0, "Local frozen program control, inspired by Code as Policies",
                              "One read-only program per batch, fresh memory per game, Docker only."),
    "r18_script": Baseline("R18Script", CORE, 0, "SocialExec P63 v01",
                           "Execute the R18 proposal directly without a model."),
    **{f"native_tom{k}": Baseline(f"ToM{k}", ("ct", "rhs"), 0, "CT Agent_ct / RHS tomsup 1.4.1",
                                 f"Order {k} as the focal actor with hidden opponent goal or previous moves only.")
       for k in range(3)},
    "random_rhs": Baseline("Random", RHS, 0, "Uniform mixed strategy", "Independent fair coin per round."),
    "wsls_rhs": Baseline("WSLS", RHS, 0, "tomsup 1.4.1", "Win-stay, lose-switch."),
    "fp_rhs": Baseline("FP", RHS, 0, "Fictitious play", "Best respond to empirical frequencies, break ties fairly."),
    "alternate_rhs": Baseline("Alternate", RHS, 0, "Local diagnostic", "Flip own previous move."),
    "lag_rhs": Baseline("BestLag", RHS, 0, "P63 RHS diagnostic",
                        "Select past lag 1..3, own/opponent and complement on completed observations."),
    "conditional_rhs": Baseline("Conditional", RHS, 0, "P63 RHS diagnostic",
                                "Predict from historical transitions after the last joint move."),
    "gated_rhs": Baseline("Gated", RHS, 0, "P63 RHS diagnostic",
                          "Conditional predictor with a minimum count and margin."),
    "smartbot_hanabi": Baseline("SmartBot", HANABI, 0, "Quuxplusone/Hanabi SmartBot.cc 96d0d35",
                                "Upstream C++ strategy with two-player HLE observation shim."),
    **{f"rule_{name.lower()}": Baseline(name, HANABI, 0, CANAAN, "Play from the focal seat's card knowledge.")
       for name in ("IGGI", "Piers", "Internal", "Outer")},
}
LOCAL_METHODS = frozenset(m for m, spec in BASELINES.items() if not spec.calls)
PYTHON_METHODS = frozenset(("codeact", "codeact_memory", "frozen_policy"))


@dataclass(frozen=True)
class FrozenProgram:
    """Source bytes are data on the host. No imports or execution before isolation."""
    benchmark: str
    source: str
    sha256: str

    @classmethod
    def read(cls, path, benchmark):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if data.get("format") != "socialrsi.frozen.v1" or data.get("benchmark") != benchmark:
            raise ValueError("Frozen policy schema or game mismatch")
        source = data.get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Empty frozen policy")
        digest = sha256(source.encode("utf-8")).hexdigest()
        if digest != data.get("sha256"):
            raise ValueError("Frozen policy digest mismatch")
        return cls(benchmark, source, digest)
