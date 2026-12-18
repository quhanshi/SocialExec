"""Repeated Hide & Seek benchmark adapter exports."""
from socialrsi.adapters.benchmarks.rhs.adapter import (
    PROTOCOL_VERSION,
    RepeatedHideSeekAdapter,
    RHSEpisodeState,
)
from socialrsi.adapters.benchmarks.rhs.diagnostic import (
    compute_brier,
    compute_mse,
    query_isolated_probability_probe,
    score_fixed_history_probe,
)
from socialrsi.adapters.benchmarks.rhs.splits import RHSSeedSpec, build_frozen_splits, load_rhs_seeds
from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession, tomsup_env_ready

UPSTREAM_COMMIT = "4ca726be1bd094401b4717db6caf2d5a68840743"

__all__ = [
    "PROTOCOL_VERSION",
    "RHSEpisodeState",
    "RHSSeedSpec",
    "RepeatedHideSeekAdapter",
    "TomSupSession",
    "UPSTREAM_COMMIT",
    "build_frozen_splits",
    "compute_brier",
    "compute_mse",
    "load_rhs_seeds",
    "query_isolated_probability_probe",
    "score_fixed_history_probe",
    "tomsup_env_ready",
]
