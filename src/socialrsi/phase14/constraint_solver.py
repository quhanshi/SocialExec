"""Compatibility shim: constraint_solver moved to socialrsi.capabilities.constraint_solver."""
from __future__ import annotations

import sys

from socialrsi.capabilities import constraint_solver as _impl

sys.modules[__name__] = _impl
