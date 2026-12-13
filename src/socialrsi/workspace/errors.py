"""Workspace validation and Docker sandbox infrastructure errors."""
from __future__ import annotations


class WorkspaceValidationError(ValueError):
    """Raised when a path, extension, or workspace quota violates configured limits."""


class DockerSandboxUnavailableError(RuntimeError):
    """Raised whenever Docker isolation is requested but daemon/image is unavailable.

    Host-side execution fallback is strictly forbidden.
    """


class SandboxInfrastructureError(RuntimeError):
    """A scored episode cannot be safely evaluated; require an explicit retry after diagnosis."""

    nonretryable = True
