"""Historical import path; isolated Docker sandbox lives in socialrsi.workspace.sandbox."""
from __future__ import annotations

import subprocess

from socialrsi.workspace.paths import (
    truncate_text as _truncate_text,
    validate_container_rel_path as _validate_rel_path,
)
from socialrsi.workspace.sandbox import (
    ALLOWED_EXTENSIONS,
    DEFAULT_IMAGE,
    MAX_FILE_BYTES,
    BashExecResult,
    IsolatedDockerSandbox as _BaseIsolatedDockerSandbox,
)


class IsolatedDockerSandbox(_BaseIsolatedDockerSandbox):
    """Compatibility subclass retaining the historical Phase 3 container name prefix."""

    def __init__(self, *, name_prefix: str = "socialrsi_p3", **kwargs):
        super().__init__(name_prefix=name_prefix, **kwargs)


__all__ = [
    "ALLOWED_EXTENSIONS",
    "BashExecResult",
    "DEFAULT_IMAGE",
    "IsolatedDockerSandbox",
    "MAX_FILE_BYTES",
    "_truncate_text",
    "_validate_rel_path",
    "subprocess",
]
