"""Compatibility shim: phase2.negotiation_env moved to socialrsi.adapters.benchmarks.interactive.negotiation_env."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.interactive import negotiation_env as _impl

sys.modules[__name__] = _impl
