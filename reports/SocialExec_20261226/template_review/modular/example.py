"""A small decision example with trusted handwritten code, no model or environment needed."""
from ..full.episode import Question, Request
from .engine import Episode
from .starter import Program


class Trade(Program):
    """A ten-point pot. Each candidate is the number of points given to the other party."""
    def seed(self, opening):
        return {}

    def update(self, memory, event_id, visible):
        # Count only observed responses at the corresponding offer.
        if "offer" in visible and "reply" in visible:
            key = visible["offer"], visible["reply"]
            memory[key] = memory.get(key, 0) + 1
        return memory

    def weight(self, c, action, outcome):
        prior = action if outcome == "yes" else 10 - action
        return prior / 10 + c.memory.get((action, outcome), 0)

    def value(self, c, field, action, outcome):
        return 10 - action if outcome == "yes" else 0

    def suggest(self, c, rows):
        return next((r["action"] for r in rows if r["rank"] == 1), None)


def demo():
    q = Question("accept", "partner", "reply", ("yes", "no"), conditional=True)
    actions = [3, 5]
    seat = Episode(Trade, [q], rank_by=q.field, legal=lambda req, a: a in req.space)
    first = seat.preview(Request("d1", {}, actions), actions)
    # A scripted decision stands in for the live model. The preview made no commitment.
    selected = seat.submit("d1", 5)
    seat.receipt("d1", selected)
    seat.observe("e1", {"offer": selected, "reply": "no"}, {("d1", "accept"): "no"})
    audit = seat.audit("d1")
    second = seat.preview(Request("d2", {}, actions), actions)
    return first, audit, second


if __name__ == "__main__":
    first, audit, second = demo()
    for i, report in enumerate((first, second), 1):
        print("Decision", i, "suggestion", report["suggestion"])
        for r in report["rows"]:
            print("  offer", r["action"], "P(yes)", r["predictions"]["accept"]["yes"],
                  "expected payoff", r["values"]["accept"], "rank", r["rank"])
    print("Decision 1 forecast status", [s["status"] for s in audit["scores"]])
