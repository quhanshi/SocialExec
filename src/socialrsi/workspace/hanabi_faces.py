"""Hanabi's model interface. Pure conversions, also shipped into the offline policy guest.

Only card ranks change units. Fireworks count completed cards, slots are zero-based,
and copies remain in array order. Neither arbitrary strings nor source code are rewritten.
"""
SCHEMA = "hanabi_face_1_to_5_v1"
RULE = ("Card ranks and REVEAL_RANK use face values 1..5. Fireworks count completed cards (0..5). "
        "A play succeeds iff rank == fireworks[color] + 1. At red progress 2, play red 3. "
        "At 5 the color is complete. Copies of rank r are rank_copies[r-1].")


def face(rank):
    if type(rank) is not int or not 0 <= rank <= 4:
        raise ValueError("expected HLE rank index 0..4")
    return rank + 1


def index(rank):
    if type(rank) is not int or not 1 <= rank <= 5:
        raise ValueError("rank must be an integer from 1 to 5")
    return rank - 1


def _convert(data, convert):
    if isinstance(data, list):
        return [_convert(v, convert) for v in data]
    if isinstance(data, tuple):
        return tuple(_convert(v, convert) for v in data)
    if not isinstance(data, dict):
        return data
    out = {}
    for k, v in data.items():
        if k == "rank" and v is not None:
            out[k] = convert(v)
        elif k == "plausible_ranks":
            out[k] = [convert(r) for r in v]
        elif k == "replies" and isinstance(v, dict):
            # Optional public-play estimates use R<rank>, C<color>, P<slot>, D<slot>.
            out[k] = {("R" + str(convert(int(a[1]))) if len(a) == 2 and a[0] == "R" and a[1].isdigit()
                       else a): value for a, value in v.items()}
        else:
            out[k] = _convert(v, convert)
    return out


def to_faces(data):
    """Convert only already-projected, seat-visible fields. This is not an observation filter."""
    return _convert(data, face)


def to_indices(data):
    return _convert(data, index)


def native_move(move):
    """Decode one model action without touching unrelated output fields or user code."""
    if isinstance(move, dict) and str(move.get("action_type", "")).strip().upper() == "REVEAL_RANK":
        return {**move, "rank": index(move.get("rank"))}
    return move


def visible_move(adapter, payload):
    """Present a normalized Action to its own author in the same units as its original prompt."""
    return to_faces(payload) if getattr(adapter, "face_values", False) else payload


def compact_hint(action, *, native=False):
    """Translate a rank hint in the compact mechanism protocol. Slots are never shifted."""
    if not isinstance(action, str) or not action.startswith("rank:"):
        return action
    r = action[5:]
    if native:
        # A malformed face hint must not accidentally become a legal native rank.
        return "rank:" + str(index(int(r))) if len(r) == 1 and r in "12345" else None
    return "rank:" + str(face(int(r)))


def compact_view(view):
    """Project the compact HLE export used by both plan probes. Only public fields enter here."""
    from copy import deepcopy

    if view.get("rank_base"):
        raise ValueError("compact observation already converted")
    out = deepcopy(view)
    out["rank_base"] = 1
    for name in ("own", "partner_knowledge"):
        for card in out[name]:
            card["ranks"] = [face(r) for r in card["ranks"]]
    out["partner_cards"] = [[c, face(r)] for c, r in out["partner_cards"]]
    out["legal"] = [compact_hint(action) for action in out["legal"]]
    for event in out["history"]:
        event["action"] = compact_hint(event["action"])
        if "revealed" in event:
            color, r = event["revealed"]
            event["revealed"] = [color, face(r)]
    return out
