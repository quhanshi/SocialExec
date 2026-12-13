"""Compatibility facade: Phase 17 runner moved to socialrsi.experiments.social_interaction."""
from __future__ import annotations

import sys

from socialrsi.experiments import social_interaction as _impl

sys.modules[__name__] = _impl
