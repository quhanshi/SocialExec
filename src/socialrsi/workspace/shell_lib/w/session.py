"""Seat-local state for the unified workspace. No host imports."""
import json
from copy import deepcopy

from . import decision, pool
from ._records import (
    _work, bounded_search, compare, confirmed, context, coverage, distinguish,
    evidence, mark, replay, sensitivity, unreviewed,
)
from ._trials import c, moves, trials, _log

__all__ = [
    "c", "moves", "new_moves", "trials", "note", "notes", "decision", "pool",
    "bounded_search", "compare", "coverage", "distinguish", "replay", "sensitivity",
    "confirmed", "evidence", "mark", "unreviewed",
]

# Restore any move prefixes stored once in the archive. Earlier contexts
# remain independent of later what-if edits to the public rows.
for _field in _log.get("history_fields", ()):
    for _before, _start in _log["views"]:
        _before[_field] = deepcopy(moves[:_start])

new_moves = trials[-1][1] if trials else moves
_path = _work / ".notes.json"
_fields = ("hypothesis", "fact", "question")


def _load():
    if _path.is_file() and _path.stat().st_size <= 4096:
        try:
            obj = json.loads(_path.read_bytes())
            if isinstance(obj, dict):
                return {k: obj[k] for k in _fields if isinstance(obj.get(k), str)}
        except (ValueError, RecursionError):
            pass
    return {}


notes = _load()


def note(**updates):
    """Replace selected private notes. An empty string clears that field."""
    if any(k not in _fields or not isinstance(v, str) or len(v) > 160 for k, v in updates.items()):
        raise ValueError("Use note(hypothesis=..., fact=..., question=...) with up to 160 characters each")
    current = {k: v for k, v in (_load() | updates).items() if v.strip()}
    _path.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
    notes.clear()
    notes.update(current)
