"""Compatibility shim: phase2.poker_solver moved to socialrsi.adapters.benchmarks.interactive.poker_solver."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.interactive import poker_solver as _impl

sys.modules[__name__] = _impl
