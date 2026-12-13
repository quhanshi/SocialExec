"""Compatibility shim: CI gateway moved to socialrsi.adapters.benchmarks.ci.gateway."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import gateway as _impl

sys.modules[__name__] = _impl
