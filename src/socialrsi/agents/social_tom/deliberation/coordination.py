"""Rank progress, clues and draw costs from current public knowledge, with no partner identity."""
from math import fsum

from socialrsi.workspace.domain import _partner_hints

from .advice import Advice
from .consequences import PlayHorizon


def clue_options(view, evidence, critical):
    """One clue can enable several slots, including through negative exclusions."""
    moves = [m for m in view["legal_moves"] if m["action_type"] in ("REVEAL_RANK", "REVEAL_COLOR")]
    goals = set(evidence["partner_playable"]) - set(evidence["partner_clue_playable"])
    for move, hint in zip(moves, evidence["hints"], strict=True):
        fresh = set(hint["touched"]) & set(hint["changed"])
        unlocked = set(hint["new_playable"])
        progress = len(fresh & goals)
        # Separate immediate guarantees, setup on playable cards, protection and tie breakers.
        score = (10*len(unlocked) + 2*sum(str(i) in critical for i in unlocked) + 2*progress
                 + .3*sum(str(i) in critical for i in fresh) + .05*len(hint["changed"])
                 + .1*len(fresh) + .1*int("rank" in move))
        yield dict(move=move, score=round(score, 5), ready=sorted(unlocked), setup=progress,
                   changed=hint["changed"])


def incoming(knowledge, last):
    """A repeated clue can touch old targets. Treat intent as a soft feature only."""
    if last.get("action_type") not in ("REVEAL_RANK", "REVEAL_COLOR"):
        return []
    return [i for i,k in enumerate(knowledge) if any(key in last and k[key] == last[key]
                                                    for key in ("color", "rank"))]


class Coordination(Advice, PlayHorizon):
    def __init__(self, view, moves):
        super().__init__(view)
        last = moves[-1]["move"] if moves else {}
        hand, partner = view["own_card_knowledge"], view["partner_hand"]
        touched = incoming(hand, last)
        known = [i for i,k in enumerate(hand) if k["color"] is not None or k["rank"] is not None]
        deck, tokens = view["deck_size"], view["information_tokens"]
        # After the final draw both players get one more turn. A clue or a hand
        # shortened without drawing indicates their final turn has already passed.
        last_chance = not deck and (len(partner) < 5 or last.get("action_type", "").startswith("REVEAL"))
        evidence = _partner_hints(view)
        ready = evidence["partner_clue_playable"]
        options = list(clue_options(view, evidence, self.audit["partner_at_risk"]))
        best = max(options, key=lambda o:o["score"], default=None)
        p, dead = self.probs, self.audit["dead"]
        # A discard loses possible points and the value of the partner's information.
        costs = [self.loss[i] + .8*chance - .7*dead[i] +
                 (.5*(i in known) + .3*(i in touched))*(1-dead[i]) for i,chance in enumerate(p)]
        drop = min(range(len(hand)), key=costs.__getitem__)
        play_value = [chance + .07*(i in touched) - .07*self.audit["lost_by_play_error"][i]
                      for i,chance in enumerate(p)]
        use = max(range(len(hand)), key=(p if last_chance else play_value).__getitem__)
        threshold = .5 if use in touched else .6
        self.audit.update(touched=touched, known=known, partner_ready=ready, best_clue=best,
                          discard_index=[round(x, 5) for x in costs], last_chance=last_chance,
                          play_index=[round(x, 5) for x in play_value], risk_threshold=threshold)
        self.note += (f"\nLast partner clue currently touches {touched}. Discard cost index, lower is better "
                      f"{self.audit['discard_index']}. It includes blocked points, playability, redundancy "
                      "and information invested. A touched card can still be unsafe or obsolete.")

        def progress(i):
            # Among guaranteed plays prioritize scarce cards, token returns and advancing a partner card.
            labels = next(g["probability"] for g in self.distributions if i in g["slots"])
            return self.loss[i] + fsum(
                mass*(int(int(label[1:]) == len(view["rank_copies"])-1+view.get("rank_base", 0))
                      + sum(c["color"] == label[0] and c["rank"] == int(label[1:])+1 for c in partner))
                for label,mass in labels.items())

        if self.certain:
            slot = max(self.certain, key=progress)
            self.advise(dict(action_type="PLAY", card_index=slot), "secure_play",
                        f"Slot {slot} is playable in every feasible hand. Prioritize a point now, "
                        "breaking ties by scarcity, information return and partner follow-through.")
        elif best and best["ready"] and not ready and not last_chance:
            self.advise(best["move"], "enable_play",
                        f"This clue makes partner slots {best['ready']} certainly playable by clues alone. "
                        "They have no such play yet. Give them that option before risking a life.")
        elif self.life > 1 and p[use] > 0 and (last_chance or p[use] >= threshold):
            why = ("Last chance for our team to score." if last_chance else
                   f"Passes the risk cutoff {threshold}. A fresh clue can suggest intent but cannot prove it.")
            self.advise(dict(action_type="PLAY", card_index=use), "weigh_play",
                        f"Slot {use} has visible play probability {p[use]:.1%} with {self.life} lives. "
                        f"{why} A miss costs a life. Check the alternatives against that risk.")
        elif best and (not any(m["action_type"] == "DISCARD" for m in view["legal_moves"])
                       or (deck and not ready and (best["setup"] or
                           (tokens > 2 and best["changed"] and costs[drop] > .25)))):
            self.advise(best["move"], "prepare_clue",
                        f"This clue narrows partner slots {best['changed']} with {tokens} tokens available. "
                        "Build toward future plays or protect scarce cards. No immediate play is promised.")
        else:
            self.advise(dict(action_type="DISCARD", card_index=drop), "restore_information",
                        f"Slot {drop} minimizes discard cost at {costs[drop]:.3f}. "
                        f"Estimated blocked points {self.loss[drop]}. Preserve invested clues and avoid "
                        + ("risking the score on the final turn." if last_chance else
                           "risking a life. Recover information for the team."))
        if self.suggestion not in view["legal_moves"]:
            raise ValueError("Inconsistent visible Hanabi options")
