"""Compatibility shim: state_ledger moved to socialrsi.capabilities.state_ledger."""
from __future__ import annotations

import sys

from socialrsi.capabilities import state_ledger as _impl

sys.modules[__name__] = _impl
