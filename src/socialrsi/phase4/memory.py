"""Compatibility shim: phase4.memory moved to socialrsi.capabilities.auto_memory."""
from __future__ import annotations

import sys

from socialrsi.capabilities import auto_memory as _impl

sys.modules[__name__] = _impl
