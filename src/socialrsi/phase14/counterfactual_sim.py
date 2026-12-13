"""Compatibility shim: counterfactual_sim moved to socialrsi.capabilities.counterfactual_sim."""
from __future__ import annotations

import sys

from socialrsi.capabilities import counterfactual_sim as _impl

sys.modules[__name__] = _impl
