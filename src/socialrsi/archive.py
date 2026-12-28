"""Resolve historical paths without rewriting frozen experiment manifests."""
from pathlib import Path

_PHASES = frozenset(f"phase{n}" for n in range(2, 18))


def repo_path(root: Path, relative: str | Path) -> Path:
    """Find archived phase files, preserving old layouts in standalone workspaces."""
    root, path = Path(root), Path(relative)
    if path.parts and path.parts[0] in _PHASES:
        archive = root / "docs" / "archive"
        if (archive / path.parts[0]).is_dir():
            return archive / path
    return root / path
