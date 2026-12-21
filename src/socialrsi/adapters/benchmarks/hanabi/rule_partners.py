# Copyright 2018 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# Modified for SocialExec. Ported from rocanaan/hanabi-ad-hoc-learning
# dde3edbf7c59d5f1edb0aae13660c06774413169, Experiments/Rulebased.
"""Canaan et al. rule orders on two-player HLE CARD_KNOWLEDGE dictionaries.

Use the worker's plausible sets in place of pyhanabi objects and a separate
random stream per episode. Keep the Python implementation's tie breaks.
"""
from __future__ import annotations

from collections import Counter
from functools import cached_property
from itertools import product
from random import Random
from typing import Any

Move = dict[str, Any]
COPIES = (3, 2, 2, 2, 1)


def _hint(card: dict, key: str) -> Move:
    return {"action_type": "REVEAL_" + key.upper(), key: card[key], "target_offset": 1}


def _play(index: int) -> Move:
    return {"action_type": "PLAY", "card_index": index}


def _discard(index: int) -> Move:
    return {"action_type": "DISCARD", "card_index": index}


class _Turn:
    def __init__(self, obs: dict, rng: Random):
        self.obs = obs
        self.rng = rng
        self.fire = obs["fireworks"]
        self.info = obs["information_tokens"]
        self.own, self.known = obs["card_knowledge"]
        self.hand = obs["observed_hands"][1]

    @cached_property
    def possibilities(self) -> list[list[tuple[str, int]]]:
        return [list(product(k["plausible_colors"], k["plausible_ranks"])) for k in self.own]

    @cached_property
    def ceiling(self) -> dict[str, int]:
        discarded = Counter((c["color"], c["rank"]) for c in self.obs["discard_pile"])
        cap = dict.fromkeys(self.fire, 5)
        for (color, rank), count in discarded.items():
            if count >= COPIES[rank]:
                cap[color] = min(cap[color], rank)
        return cap

    def useless(self, color: str, rank: int) -> bool:
        return rank < self.fire[color] or rank >= self.ceiling[color]

    @cached_property
    def unseen(self) -> dict[tuple[str, int], int]:
        visible = Counter((c["color"], c["rank"]) for c in self.hand + self.obs["discard_pile"])
        visible.update((c, r) for c, height in self.fire.items() for r in range(height))
        return {(c, r): copies - visible[c, r] for c in self.fire for r, copies in enumerate(COPIES)}

    def most_likely(self, *, discard: bool = False) -> tuple[int, float]:
        # Independent slot marginals, as in the reference. Do not subtract
        # inferred cards in other own slots or condition on conventions.
        probs = []
        for options in self.possibilities:
            total = hits = 0
            for c, r in options:
                count = self.unseen[c, r]
                total += count
                matches = self.useless(c, r) if discard else r == self.fire[c]
                if matches:
                    hits += count
            probs.append(hits / total)
        best = max(probs)
        return probs.index(best), best

    def probable_play(self, threshold: float = 0.6, *, require_life: bool = True) -> Move | None:
        if require_life and self.obs["life_tokens"] <= 1:
            return None
        index, prob = self.most_likely()
        if prob >= threshold:
            return _play(index)

    def probable_discard(self, threshold: float) -> Move | None:
        if self.info < 8:
            index, prob = self.most_likely(discard=True)
            if prob >= threshold:
                return _discard(index)

    def certain(self) -> Move | None:
        for i, k in enumerate(self.own):
            if k["color"] is not None and k["rank"] == self.fire[k["color"]]:
                return _play(i)

    def safe(self) -> Move | None:
        for i, options in enumerate(self.possibilities):
            if all(self.fire[c] == r for c, r in options):
                return _play(i)

    def osawa_discard(self) -> Move | None:
        if self.info == 8:
            return None
        for i, k in enumerate(self.own):
            c, r = k["color"], k["rank"]
            if c is not None and (self.fire[c] == 5 or (r is not None and self.useless(c, r))):
                return _discard(i)
            if r is not None and r < min(self.fire.values()):
                return _discard(i)
        # The reference's second pass checks blocked stacks only.
        for i, options in enumerate(self.possibilities):
            if all(r >= self.ceiling[c] for c, r in options):
                return _discard(i)

    def oldest(self) -> Move | None:
        if self.info < 8:
            return _discard(0)

    def random_discard(self) -> Move | None:
        if self.info < 8:
            return _discard(self.rng.randrange(len(self.own)))

    def random_hint(self) -> Move | None:
        if self.info:
            return _hint(self.rng.choice(self.hand), self.rng.choice(("rank", "color")))

    def hint_playable(self, *, internal: bool = False) -> Move | None:
        if self.info:
            for card, k in zip(self.hand, self.known):
                if card["rank"] == self.fire[card["color"]]:
                    if internal:
                        return _hint(card, self.rng.choice(("rank", "color")))
                    for key in ("rank", "color"):
                        if k[key] is None:
                            return _hint(card, key)

    def hint_unknown(self, *, useless_only: bool = False) -> Move | None:
        if self.info < (2 if useless_only else 1):
            return None
        for card, k in zip(self.hand, self.known):
            if useless_only and not self.useless(card["color"], card["rank"]):
                continue
            for key in ("color", "rank"):
                if k[key] is None:
                    return _hint(card, key)

    def dispensable(self) -> Move | None:
        # Piers uses tell_dispensable_factory(3), with a strict comparison.
        if 0 < self.info < 3:
            for card, k in zip(self.hand, self.known):
                height = self.fire[card["color"]]
                if k["color"] is None and height == 5:
                    return _hint(card, "color")
                if k["rank"] is None and card["rank"] < min(self.fire.values()):
                    return _hint(card, "rank")
                if card["rank"] < height and (k["color"] is None) != (k["rank"] is None):
                    return _hint(card, "color" if k["color"] is None else "rank")

    def iggi(self) -> Move | None:
        return self.certain() or self.safe() or self.hint_playable() or self.osawa_discard() or self.oldest()

    def internal(self) -> Move | None:
        return (self.safe() or self.osawa_discard() or self.hint_playable(internal=True)
                or self.random_hint() or self.random_discard())

    def outer(self) -> Move | None:
        return (self.safe() or self.osawa_discard() or self.hint_playable()
                or self.hint_unknown() or self.random_discard())

    def piers(self) -> Move | None:
        if self.obs["deck_size"] == 0 and self.obs["life_tokens"] > 1:
            return self.probable_play(0.0)
        return (self.safe() or self.probable_play() or self.hint_playable() or self.dispensable()
                or self.osawa_discard() or self.oldest() or self.random_hint() or self.random_discard())

    def van_den_bergh(self) -> Move | None:
        # Upstream tell_most_information computes a move but always returns None.
        return (self.probable_play() or self.safe() or self.probable_discard(0.99)
                or self.hint_playable() or self.hint_unknown(useless_only=True) or self.probable_discard(0.0))

    def flawed(self) -> Move | None:
        return (self.safe() or self.probable_play(0.25, require_life=False) or self.random_hint()
                or self.osawa_discard() or self.oldest() or self.random_discard())

    def legal_random(self) -> Move:
        return self.rng.choice(self.obs["legal_moves"])


RULES = {
    "iggi": _Turn.iggi,
    "internal": _Turn.internal,
    "outer": _Turn.outer,
    "piers": _Turn.piers,
    "van_den_bergh": _Turn.van_den_bergh,
    "flawed": _Turn.flawed,
    "legal_random": _Turn.legal_random,
}


class RulePartner:
    """A new instance is created on reset, including when replaying a checkpoint."""

    def __init__(self, name: str, *, seed: int = 0):
        self.name = name
        self.rng = Random(seed)

    def act(self, p_obs: dict, session: Any = None, player_id: int = 0) -> Move | None:
        if p_obs["current_player_offset"] != 0:
            return None
        turn = _Turn(p_obs, self.rng)
        return RULES[self.name](turn) or turn.legal_random()
