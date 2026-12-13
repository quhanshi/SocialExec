"""Compatibility shim: CI dual adapter moved to socialrsi.adapters.benchmarks.ci.dual_adapter."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import dual_adapter as _impl

sys.modules[__name__] = _impl
