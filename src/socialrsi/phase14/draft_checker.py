"""Compatibility shim: draft_checker moved to socialrsi.capabilities.draft_checker."""
from __future__ import annotations

import sys

from socialrsi.capabilities import draft_checker as _impl

sys.modules[__name__] = _impl
