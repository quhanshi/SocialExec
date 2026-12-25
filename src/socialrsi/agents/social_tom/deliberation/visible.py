"""Diagnostics for the explicit SocialExec+Domain treatment. No access to the engine or hidden labels."""
from collections import Counter
from math import fsum

from socialrsi.workspace import domain

from .negotiation import Negotiation


class LagEvidence:
    """Test fixed one-step hypotheses on earlier revealed transitions before making a new prediction."""

    def __init__(self, view):
        history = view["round_history"]
        self.role = view["role"]
        self.consensus = None
        estimates = []
        directions = set()
        for key in ("my_choice", "opponent_choice"):
            # A hypothesis predicts the other player, independently of our incentive to match or differ.
            pairs = [(a[key], b["opponent_choice"]) for a,b in zip(history,history[1:])]
            n = len(pairs)
            if not n:
                continue
            same = sum(x == y for x,y in pairs)
            latest = history[-1][key]
            next_choice = latest if same > n/2 else 1-latest if same < n/2 else None
            # Sequential scoring of a learned alternative. Never fit a transition on its own target.
            trained = [[1,1],[1,1]]
            losses = []
            for x,y in pairs:
                losses.append((trained[x][1]/sum(trained[x])-y)**2)
                trained[x][y] += 1
            counts = trained[latest]
            estimates.append(dict(field=key, transitions=n, same=same, opposite=n-same, latest=latest,
                                  empirical_p1=round(counts[1]/sum(counts),4), brier=round(fsum(losses)/n,4),
                                  next_if_pattern=next_choice))
            if n >= 3 and same in (0,n) and len({x for x,_ in pairs}) > 1:
                directions.add(next_choice)
        if len(directions)==1:
            self.consensus = next(iter(directions))
        self.audit = dict(transitions=estimates, exact_pattern=self.consensus)
        lines = ["One-step tests, earlier transitions only. Target = THEIR next choice. "
                 "same/opposite count exact relations to a previous bit. Learned P(1) uses add-one smoothing "
                 "for the current condition. Brier is sequential (lower is better; even odds 0.25)."]
        for x in estimates:
            lines.append(f"Previous {x['field']} now {x['latest']}: same {x['same']}, opposite {x['opposite']}, "
                         f"if dominant relation persists their next bit = {x['next_if_pattern']}; "
                         f"learned P(1) {x['empirical_p1']}, Brier {x['brier']}.")
        if not estimates:
            lines.append("No transitions yet.")
        lines.append("Check whether a regularity persists before exploiting it. Seeker wins on a match, hider "
                     "on a mismatch. If there is no credible predictive edge, an independent private random bit "
                     "is safer than switching or repeating predictably. Bash can sample one.")
        self.note = "\n".join(lines)

    def reason(self, action):
        if self.consensus is not None and ((action["action"]==self.consensus) != (self.role=="seeker")):
            return "opposite_objective", ("This draft would lose if the exact lag pattern continued. Check the "
                                          "direction of your payoff and whether the pattern still applies.")
        return "", ""

    def reject(self, action):
        # No statistical guess precludes a legal action.
        return False


class CardEvidence:
    """Supplement the standard visible risks with unreachable ranks and action-level conflicts."""

    def __init__(self, view):
        evidence = domain.hanabi_evidence(view, {"all_slots":True})
        discarded = Counter((x["color"],x["rank"]) for x in view["discard_pile"])
        copies = view["rank_copies"]
        base = view.get("rank_base", 0)
        ceiling = {color:next((r for r in range(top,len(copies)) if discarded[color,r+base]>=copies[r]), len(copies))
                   for color,top in view["fireworks"].items()}
        self.probs = evidence["playable"]
        self.life = view["life_tokens"]
        self.critical = evidence["critical_discard"]
        self.certain = [i for i,p in enumerate(self.probs) if p == 1]
        dead = [None]*len(self.probs)
        self.distributions = evidence["groups"]
        for group in self.distributions:
            used = fsum(p for label,p in group["probability"].items()
                        if not view["fireworks"][label[0]] <= int(label[1:])-base < ceiling[label[0]])
            for i in group["slots"]:
                dead[i] = round(max(0., min(1., used)), 5)
        self.audit = dict(dead=dead, certain=self.certain, remaining_lives=self.life, ceiling=ceiling)
        self.note = (f"Current slots from zero. Guaranteed playable by visible constraints {self.certain}. "
                     f"P(already played or unreachable because a prerequisite is gone) {dead}. "
                     f"Remaining lives {self.life}. Check indices after any draw. A partner hint also excludes "
                     "the untouched cards. Prioritize certain progress, clues enabling immediate plays and "
                     "protecting endangered cards. Avoid wasting clues on redundant info. Losing the last life "
                     "sets the entire score to zero. Consider the final turn order when the deck is empty.")

    def reason(self, action):
        move, slot = action.get("action_type"), action.get("card_index")
        if self.reject(action):
            return "impossible_play", "Visible constraints exclude a successful play at this exact index."
        if move=="PLAY" and self.probs[slot]<1 and (self.life==1 or self.certain):
            return "avoidable_risk", "Check the exact probability, remaining lives and any certain play."
        if move=="DISCARD" and (self.probs[slot] == 1 or
                                self.critical[slot] == 1 and self.audit["dead"][slot] < 1):
            return "discard_risk", "Check whether this slot could score now or is the last unplayed copy."
        return "", ""

    def reject(self, action):
        return action.get("action_type")=="PLAY" and self.probs[action["card_index"]]==0


def evidence_for(game, projection, workspace):
    view = projection["parameters"]
    if game=="ct":
        return Negotiation(view, projection["public_moves"], projection["context"]["seat"], workspace.offer_data)
    if game=="rhs":
        return LagEvidence(view)
    if game=="hanabi":
        return CardEvidence(view)
    raise ValueError("Unsupported domain evidence")
