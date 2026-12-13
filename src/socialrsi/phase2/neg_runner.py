"""Compatibility shim: phase2.neg_runner moved to socialrsi.experiments.preliminary_interactive.neg_runner."""
from __future__ import annotations

import sys

from socialrsi.experiments.preliminary_interactive import neg_runner as _impl

sys.modules[__name__] = _impl
