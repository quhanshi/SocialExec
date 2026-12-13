"""Compatibility shim: phase2.harnesses moved to socialrsi.experiments.preliminary_interactive.harnesses."""
from __future__ import annotations

import sys

from socialrsi.experiments.preliminary_interactive import harnesses as _impl

sys.modules[__name__] = _impl
