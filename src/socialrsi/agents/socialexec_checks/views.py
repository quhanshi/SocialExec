"""Bounded, value-free field descriptions derived from the projected seat data."""
from __future__ import annotations

import re


def _types(values):
    return "|".join(sorted({"None" if v is None else type(v).__name__ for v in values}))


def fields(records):
    """Only describe keys, never insert observations or user-supplied field names into the prompt."""
    records = [r for r in records if isinstance(r, dict)]
    keys = sorted({k for r in records for k in r if isinstance(k, str) and re.fullmatch("[a-z_]{1,36}", k)})
    return "{" + ", ".join(f"{k}:{_types(r[k] for r in records if k in r)}" for k in keys[:12]) + "}"


def view_hint(c, moves, signals=()):
    """No instance labels or history values. Paths name the actual Python members used in Bash."""
    lines = ["Python: standard library plus workspace modules (import w, signals). "
             "w.moves is completed public history, never legal options. "
             "w.trials[i] is a (prior_context, replies) tuple."]
    if moves:
        lines.append("w.moves[i] " + fields(moves))
    if c.get("legal_moves"):
        lines.append("Iterate w.c['legal_moves'] for current actions " + fields(c["legal_moves"]) + ".")
        if moves and "move" in moves[-1]:
            lines.append("Prior actions live in w.moves[i]['move'].")
    if c.get("round_history"):
        lines.append("w.c['round_history'][i] " + fields(c["round_history"]))
    board, names = c.get("board"), c.get("color_names")
    if board and names and all(type(x) is int and 0 <= x < len(names) for row in board for x in row):
        lines.append("w.c['board'][r][col] is already an integer color index i. "
                     "w.c['color_names'][i] is its display name.")
    if c.get("partner_hand"):
        lines.append("w.c['partner_hand'][i] " + fields(c["partner_hand"]) + ".")
    if c.get("own_card_knowledge"):
        lines.append("w.c['own_card_knowledge'][i] " + fields(c["own_card_knowledge"]) + ".")
    if "rank_copies" in c and "fireworks" in c:
        if c.get("rank_base") == 1:
            lines.append("Card ranks are 1..5. Playable iff rank == w.c['fireworks'][color]+1.")
        else:
            lines.append("All rank fields are zero-based. Playable iff rank == w.c['fireworks'][color].")
    if signals:
        lines.append("Use signals." + signals[0] + "(...) for the helper module, not w." + signals[0] + ".")
    return "\n".join(lines)[:1100]


def error_hint(stderr, c, moves, signals):
    if not isinstance(stderr, str):
        return ""
    missing = re.search(r"module 'w' has no attribute '([a-zA-Z_]\w*)'", stderr)
    if missing and missing[1] in signals:
        return f"Use import signals and signals.{missing[1]}(...)."
    if any(tag in stderr for tag in ("KeyError:", "AttributeError:", "TypeError:", "ModuleNotFoundError:")):
        return view_hint(c, moves, signals)
    return ""
