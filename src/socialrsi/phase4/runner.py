"""Compatibility shim: phase4.runner moved to socialrsi.experiments.preliminary_memory."""
from __future__ import annotations

import sys

from socialrsi.experiments import preliminary_memory as _impl

sys.modules[__name__] = _impl
