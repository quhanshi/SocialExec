"""Earlier seat views paired with subsequent public moves, in time order."""
import json
from pathlib import Path

from . import context as c

_log = json.loads(Path("/work/trials.json").read_bytes())
moves = _log["moves"]
_views = _log["views"]
_ends = [start for _, start in _views[1:]] + [len(moves)]
trials = [(before, moves[start:end]) for (before, start), end in zip(_views, _ends)]
