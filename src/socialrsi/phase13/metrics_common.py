"""Compatibility shim: CI scoring & diagnostics moved to socialrsi.adapters.benchmarks.ci.scoring."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import scoring as _impl

sys.modules[__name__] = _impl
