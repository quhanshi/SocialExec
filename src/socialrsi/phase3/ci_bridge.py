"""Compatibility shim: phase3.ci_bridge moved to socialrsi.experiments.preliminary_tool_access."""
from __future__ import annotations

import sys

from socialrsi.experiments import preliminary_tool_access as _impl

sys.modules[__name__] = _impl
