"""Compatibility shim: CI dual workspace moved to socialrsi.adapters.benchmarks.ci.dual_workspace."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import dual_workspace as _impl

sys.modules[__name__] = _impl
