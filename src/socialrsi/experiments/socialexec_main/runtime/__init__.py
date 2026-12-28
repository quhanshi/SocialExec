"""Trusted SocialExec scripts. The model can never install code in this package."""
from functools import lru_cache
from pathlib import Path

# Read only this explicit set, never a path supplied by a model or a workspace.
_FILES = ("loop.py", "sessions.py", "versions.py", "plans.py", "feedback.py")


@lru_cache(maxsize=1)
def _frozen():
    root = Path(__file__).parent
    return tuple(("runtime/" + name, (root / name).read_text(encoding="utf8")) for name in _FILES)


def runtime_sources():
    """A per-seat view of the same trusted sources used by this process."""
    return dict(_frozen())
