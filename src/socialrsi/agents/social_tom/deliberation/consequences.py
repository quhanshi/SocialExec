"""Visible opportunity costs of future plays and predictability of the focal actor."""
from collections import Counter
from math import fsum

from .visible import CardEvidence, LagEvidence


class PlayHorizon(CardEvidence):
    """Value a last copy by the number of reachable ranks that would be lost with it."""

    def __init__(self, view):
        super().__init__(view)
        self.live_deck = view["deck_size"] > 0
        excluded = [slot for slot,p in enumerate(self.probs) if p == 0]
        self.excluded_text = f"PLAY cannot succeed at slots {excluded} (zero-based)." if excluded else ""
        if excluded:
            self.note += "\n" + self.excluded_text
        self.loss = [0.] * len(self.probs)
        misplay = [0.] * len(self.probs)
        removed = Counter((c["color"],c["rank"]) for c in view["discard_pile"])

        base = view.get("rank_base", 0)

        def lost_points(color, rank):
            if (view["fireworks"][color] <= rank-base < self.audit["ceiling"][color] and
                    view["rank_copies"][rank-base] - removed[color,rank] == 1):
                return self.audit["ceiling"][color] - (rank-base)
            return 0

        for group in self.distributions:
            effects = [(p * lost_points(k[0],int(k[1:])), view["fireworks"][k[0]] + base == int(k[1:]))
                       for k,p in group["probability"].items()]
            for slot in group["slots"]:
                self.loss[slot] = round(fsum(x for x,_ in effects), 4)
                misplay[slot] = round(fsum(x for x,playable in effects if not playable), 4)
        partner = {str(i):lost_points(c["color"],c["rank"]) for i,c in enumerate(view["partner_hand"])
                   if lost_points(c["color"],c["rank"])}
        self.audit.update(lost_if_discard=self.loss, lost_by_play_error=misplay, partner_at_risk=partner)
        self.note += (f"\nExpected drop in the maximum still reachable points if discarded {self.loss}; "
                      f"from failed plays {misplay}. These are uniform-draw ceiling losses, not final scores. "
                      f"Partner slot -> points blocked if lost {partner}. "
                      "Use a safe discard when available. Consider protecting endangered cards through clues "
                      "without delaying guaranteed progress. Late in the game favor points still achievable.")

    def reason(self, action):
        reason, note = super().reason(action)
        if reason == "impossible_play":
            return reason, (note + " Choose another legal action. To cite the exact observation, copy this "
                             f'earlier excerpt as the evidence string: "{self.excluded_text}"')
        if reason:
            return reason,note
        if (action["action_type"] == "DISCARD" and self.live_deck and
                self.loss[action["card_index"]] > 0 and 1 in self.audit["dead"]):
            return "discard_alternative", ("At least one slot is already useless. Check whether discarding "
                                           "a different slot risks blocking reachable ranks.")
        return "", ""


def sequential_scores(history, target):
    """Test predictability from the last public action pair, strictly before updating each observation."""
    errors = []
    trained = {}
    for left,right in zip(history, history[1:]):
        condition = left["my_choice"],left["opponent_choice"]
        counts = trained.setdefault(condition, [1,1])
        actual = right[target]
        errors.append((counts[1]/sum(counts)-actual)**2)
        counts[actual] += 1
    if not errors:
        return None
    return round(fsum(errors)/len(errors),4)


class Exposure(LagEvidence):
    """Report both sides' predictability, without forcing a mixed strategy."""

    def __init__(self, view):
        super().__init__(view)
        history = view["round_history"]
        own = sequential_scores(history, "my_choice")
        other = sequential_scores(history, "opponent_choice")
        self.audit.update(own_brier=own, opponent_brier=other)
        if own is not None:
            self.note += (f"\nLearned from the previous action pair, sequential Brier: predicting your bit "
                          f"{own}, their bit {other}. Lower means easier to predict for this model. "
                          "When a simple relation keeps working, use it while checking for change. "
                          "Otherwise do not pay for a predictable pattern of your own. If mixing, sample "
                          "independently rather than forcing alternation or balancing a short run.")


def evidence_with_horizon(game, projection, workspace):
    view = projection["parameters"]
    if game == "ct":
        from .horizon import BargainingHorizon
        return BargainingHorizon(view, projection["public_moves"], projection["context"]["seat"], workspace.offer_data)
    if game == "rhs":
        return Exposure(view)
    if game == "hanabi":
        return PlayHorizon(view)
    raise ValueError("Unsupported domain evidence")
