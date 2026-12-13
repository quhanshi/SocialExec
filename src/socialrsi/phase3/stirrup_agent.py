"""Compatibility shim: phase3.stirrup_agent moved to socialrsi.agents.stirrup_driver."""
from __future__ import annotations

import sys

from socialrsi.agents import stirrup_driver as _impl

sys.modules[__name__] = _impl
