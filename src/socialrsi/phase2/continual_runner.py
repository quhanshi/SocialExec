"""Compatibility shim: phase2.continual_runner moved to socialrsi.experiments.preliminary_interactive.continual_runner."""
from __future__ import annotations

import sys

from socialrsi.experiments.preliminary_interactive import continual_runner as _impl

sys.modules[__name__] = _impl
