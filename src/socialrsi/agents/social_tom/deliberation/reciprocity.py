"""Test lag relations before considering strategic adaptation in a binary zero-sum game."""
from math import sqrt

from .advice import Advice
from .consequences import Exposure


def probe(history):
    """Only a provisional test at two transitions. Prefer the relation with our own probe."""
    if len(history) != 3:
        return None
    for field in ("my_choice", "opponent_choice"):
        if history[0][field] == history[1][field]:
            continue
        inversion = history[0][field] ^ history[1]["opponent_choice"]
        if history[1][field] ^ history[2]["opponent_choice"] == inversion:
            return history[-1][field] ^ inversion
    return None


def pressure(history, role):
    """An incentive index in action coordinates. No estimates of latent opponent parameters.

    The last winning action is a tempting public target for imitation. Subtract that
    one-step adjustment from our last action, discounting a response the other player
    can anticipate. Independently penalize exposure from our cumulative imbalance.
    """
    last = history[-1]
    target = last["opponent_choice"] ^ int(role == "hider")
    adjustment = 2 * (last["my_choice"] - target)
    excess = sum(2*h["my_choice"] - 1 for h in history)
    value = adjustment - excess / sqrt(len(history))
    side = 1-last["my_choice"] if abs(value) < 1e-9 else int(value > 0)
    return side, dict(last_winner=target, counter_adjustment=adjustment, excess=excess,
                      index=round(value, 5))


class Reciprocity(Advice, Exposure):
    def __init__(self, view):
        super().__init__(view)
        h = view["round_history"]
        tentative = probe(h)
        forecast = self.consensus if self.consensus is not None else tentative
        # Keep descriptive diagnostics separate from the response model and the payoff sign.
        self.note = "Earlier transitions only, predicting THEIR next bit. "
        for test in self.audit["transitions"]:
            self.note += (f"After {test['field']}: same {test['same']}, opposite {test['opposite']}. ")
        if h:
            self.note += (f"Previous-pair sequential Brier on your bit {self.audit['own_brier']}, "
                          f"on theirs {self.audit['opponent_brier']}. Lower is more predictable.")
        loss_terms = None
        if forecast is not None:
            side = forecast ^ int(self.role == "hider")
            rule = "match" if self.role == "seeker" else "differ from"
            tested = self.consensus is not None
            kind = "lag_response" if tested else "test_lag"
            rationale = (f"If the prior relation continues, {rule} their predicted {forecast} as {self.role}. "
                         + ("Both inputs observed with no exceptions. Exploit until contradicted."
                            if tested else "Both inputs seen only once. Test this provisional lag signal."))
        elif len(h) < 2:
            side = 0 if not h else 1-h[-1]["my_choice"]
            kind = "elicit_response"
            rationale = ("Probe both inputs in order, starting with 0. No evidence for a side yet."
                         if not h else "Probe the other input now so their later replies can be distinguished.")
        else:
            side, loss_terms = pressure(h, self.role)
            kind = "anticipate_response"
            rationale = (f"Adaptive response index {loss_terms['index']} points to action {side}. "
                         f"Last winning action was {loss_terms['last_winner']}. They may anticipate chasing it. "
                         f"Counter that predictable adjustment ({loss_terms['counter_adjustment']:+d}) and "
                         f"subtract your excess of ones ({loss_terms['excess']:+d}) divided by sqrt({len(h)}). "
                         "Positive favors 1, negative 0, break exact ties by switching. This already accounts "
                         "for your payoff role. It is a response hypothesis, not a probability. Recompute each round.")
        self.audit.update(probe=tentative, response=loss_terms)
        self.advise(dict(action=side), kind, rationale, review=len(h) >= 2)
