"""Compatibility shim: CI Docker runner moved to socialrsi.adapters.benchmarks.ci.docker_runner."""
from __future__ import annotations

import sys

from socialrsi.adapters.benchmarks.ci import docker_runner as _impl

sys.modules[__name__] = _impl
