"""Explicit, inspectable decision hypotheses. Only the acting model submits an action."""
from .review import compact


class Advice:
    def advise(self, action, kind, rationale, *, review=True):
        self.suggestion = action
        self.kind = kind
        self.review_difference = review
        # A short excerpt in the delivered evidence is also usable in a grounded review.
        self.excerpt = f"Current candidate {compact(action)}. {rationale.split('. ')[0].rstrip('.')}."
        self.audit.update(candidate=action, mechanism=kind, review_difference=review)
        self.note += (
            "\nDecision comparison from your current observations. "
            f"Current candidate {compact(action)}. {rationale} "
            "Use this as the default after checking legality and assumptions. Depart when you see "
            "stronger specific evidence. The final choice is yours. No extra tool call is needed to copy data."
        )

    def reason(self, action):
        if action == self.suggestion:
            return "", ""
        reason, detail = super().reason(action)
        if not reason and not self.review_difference:
            return "", ""
        return (reason or self.kind,
                (detail + " " if detail else "") + "Compare your draft with the following earlier finding. "
                "Check the tradeoff before deciding whether to change. " + self.excerpt)
