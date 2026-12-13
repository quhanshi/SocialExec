"""Compatibility shim: CI observations moved to socialrsi.adapters.benchmarks.ci.observations."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import observations as _impl

sys.modules[__name__] = _impl
