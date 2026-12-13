"""Compatibility shim: phase2.poker_opponents moved to socialrsi.adapters.benchmarks.interactive.poker_opponents."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.interactive import poker_opponents as _impl

sys.modules[__name__] = _impl
