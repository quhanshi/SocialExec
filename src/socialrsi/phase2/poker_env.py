"""Compatibility shim: phase2.poker_env moved to socialrsi.adapters.benchmarks.interactive.poker_env."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.interactive import poker_env as _impl

sys.modules[__name__] = _impl
