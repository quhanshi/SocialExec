"""Hand-filled examples for offline tests. No benchmark-specific code in the shared parts."""
from .starter import Rules


class Seek(Rules):
    def group_key(self, before, action):
        return before["history"][-1]["my_choice"] if before["history"] else "start"

    def value(self, before, action, outcome):
        return 1 if (action == outcome) == (before["role"] == "seeker") else -1


class Clues(Rules):
    def matches(self, obj, action):
        if action["action_type"] == "REVEAL_RANK":
            return obj["rank"] == action["rank"]
        if action["action_type"] == "REVEAL_COLOR":
            return obj["color"] == action["color"]

    def edits(self, event, order):
        if event["move"]["action_type"] not in ("PLAY", "DISCARD"):
            return []
        changes = [(event["move"]["card_index"], 1, ())]
        if event["draw"]:
            changes.append((len(order) - 1, 0, (f"draw-{event['id']}",)))
        return changes


def partner_events(state, events):
    """Derive draw availability from the PUBLIC deck size at registration."""
    remaining = state["deck_size"]
    for row in events:
        if row["player"] != state["seat"]:
            yield dict(row, draw=remaining > 0)
        if row["move"]["action_type"] in ("PLAY", "DISCARD"):
            remaining = max(remaining - 1, 0)
