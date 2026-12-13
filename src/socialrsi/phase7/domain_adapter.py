"""Compatibility shim: domain_adapter moved to socialrsi.capabilities.domain_rules."""
from __future__ import annotations

import sys

from socialrsi.capabilities import domain_rules as _impl

sys.modules[__name__] = _impl
