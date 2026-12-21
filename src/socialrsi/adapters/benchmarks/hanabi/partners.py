"""Frozen rule-based Hanabi partners operating strictly on their own SeatView/observation."""
from __future__ import annotations

from functools import partial
from typing import Any

from .rule_partners import COPIES, RULES, RulePartner

# Standard 2-player 5-color 5-rank deck multiplicity per rank index 0..4.
RANK_MULTIPLICITY = dict(enumerate(COPIES))

# Deck and partner selection are independent. By default use the pool with
# the same name as the deck split. Stress cases are always opt-in.
PARTNER_POOLS = {
    "smoke": ("hle_simple", "legal_random"),
    "offline_dev": ("conservative_safe", "iggi"),
    "screen": ("iggi", "internal", "outer", "piers"),
    "holdout": ("van_den_bergh", "rank_first_holdout"),
    "stress": ("flawed", "hle_simple"),
}


def _is_card_playable(color: str, rank: int, fireworks: dict[str, int]) -> bool:
    return int(fireworks.get(color, 0)) == int(rank)


def _is_card_dead(color: str, rank: int, fireworks: dict[str, int]) -> bool:
    return int(rank) < int(fireworks.get(color, 0))


def _provably_playable_from_knowledge(kn: dict[str, Any], fireworks: dict[str, int]) -> bool:
    colors = kn.get("plausible_colors") or []
    ranks = kn.get("plausible_ranks") or []
    if not colors or not ranks:
        return False
    return all(_is_card_playable(c, r, fireworks) for c in colors for r in ranks)


def _provably_dead_from_knowledge(kn: dict[str, Any], fireworks: dict[str, int], discard_pile: list[dict[str, Any]]) -> bool:
    colors = kn.get("plausible_colors") or []
    ranks = kn.get("plausible_ranks") or []
    if not colors or not ranks:
        return False
    if all(_is_card_dead(c, r, fireworks) for c in colors for r in ranks):
        return True
    return False


class ConservativeSafePartner:
    """Rule partner (conservative_safe_v1): only plays when public knowledge proves 100% playable."""

    name = "conservative_safe"

    def act(self, p_obs: dict[str, Any], session: Any = None, player_id: int = 0) -> dict[str, Any]:
        fireworks = dict(p_obs["fireworks"])
        own_kn = p_obs["card_knowledge"][0]
        partner_hand = p_obs["observed_hands"][1]
        partner_kn = p_obs["card_knowledge"][1]
        info_tokens = int(p_obs["information_tokens"])
        discard_pile = p_obs.get("discard_pile") or []

        # 1. Play only if 100% provably playable from own card_knowledge.
        for idx, kn in enumerate(own_kn):
            if _provably_playable_from_knowledge(kn, fireworks):
                return {"action_type": "PLAY", "card_index": idx}

        # 2. Hint a playable card in partner's hand that lacks color or rank hint.
        if info_tokens > 0:
            for card, kn in zip(partner_hand, partner_kn):
                if _is_card_playable(card["color"], card["rank"], fireworks):
                    if kn.get("color") is None:
                        return {"action_type": "REVEAL_COLOR", "color": card["color"], "target_offset": 1}
                    if kn.get("rank") is None:
                        return {"action_type": "REVEAL_RANK", "rank": card["rank"], "target_offset": 1}

        # 3. Discard provably dead card if below max info tokens (8).
        if info_tokens < 8:
            for idx, kn in enumerate(own_kn):
                if _provably_dead_from_knowledge(kn, fireworks, discard_pile):
                    return {"action_type": "DISCARD", "card_index": idx}
            # Otherwise discard oldest unhinted card, falling back to index 0.
            for idx, kn in enumerate(own_kn):
                if kn.get("color") is None and kn.get("rank") is None:
                    return {"action_type": "DISCARD", "card_index": idx}
            return {"action_type": "DISCARD", "card_index": 0}

        # 4. At 8 info tokens, give an informative hint to partner (prefer unhinted color of highest utility or card 0).
        for card, kn in zip(partner_hand, partner_kn):
            if kn.get("color") is None:
                return {"action_type": "REVEAL_COLOR", "color": card["color"], "target_offset": 1}
        return {"action_type": "REVEAL_RANK", "rank": partner_hand[0]["rank"], "target_offset": 1}


class RankFirstHoldoutPartner:
    """Reserved holdout partner (rank_first_holdout_v1): prioritizes rank hints & newest-slot chop."""

    name = "rank_first_holdout"

    def act(self, p_obs: dict[str, Any], session: Any = None, player_id: int = 0) -> dict[str, Any]:
        fireworks = dict(p_obs["fireworks"])
        own_kn = p_obs["card_knowledge"][0]
        partner_hand = p_obs["observed_hands"][1]
        partner_kn = p_obs["card_knowledge"][1]
        info_tokens = int(p_obs["information_tokens"])

        # 1. Play newest provably playable card (scan right-to-left).
        for idx in range(len(own_kn) - 1, -1, -1):
            if _provably_playable_from_knowledge(own_kn[idx], fireworks):
                return {"action_type": "PLAY", "card_index": idx}

        # 2. Prefer REVEAL_RANK for playable partner cards, then REVEAL_COLOR.
        if info_tokens > 0:
            for card, kn in zip(partner_hand, partner_kn):
                if _is_card_playable(card["color"], card["rank"], fireworks) and kn.get("rank") is None:
                    return {"action_type": "REVEAL_RANK", "rank": card["rank"], "target_offset": 1}
            for card, kn in zip(partner_hand, partner_kn):
                if _is_card_playable(card["color"], card["rank"], fireworks) and kn.get("color") is None:
                    return {"action_type": "REVEAL_COLOR", "color": card["color"], "target_offset": 1}

        # 3. Discard newest unhinted card (right-to-left) when info < 8.
        if info_tokens < 8:
            for idx in range(len(own_kn) - 1, -1, -1):
                if own_kn[idx].get("color") is None and own_kn[idx].get("rank") is None:
                    return {"action_type": "DISCARD", "card_index": idx}
            return {"action_type": "DISCARD", "card_index": len(own_kn) - 1}

        # 4. At 8 info tokens, reveal rank of newest card.
        return {"action_type": "REVEAL_RANK", "rank": partner_hand[-1]["rank"], "target_offset": 1}


class HLESimplePartner:
    """Upstream HLE SimpleAgent wrapper calling into HLEDockerSession."""

    name = "hle_simple"

    def act(self, p_obs: dict[str, Any], session: Any = None, player_id: int = 0) -> dict[str, Any]:
        if session is None:
            raise RuntimeError("HLESimplePartner requires an active HLEDockerSession")
        return session.simple_agent_act(player_id)


PARTNERS: dict[str, Any] = {
    "hle_simple": HLESimplePartner,
    "conservative_safe": ConservativeSafePartner,
    "rank_first_holdout": RankFirstHoldoutPartner,
    **{name: partial(RulePartner, name) for name in RULES},
}


def build_hanabi_partner(name: str, *, seed: int = 0) -> Any:
    if name not in PARTNERS:
        raise ValueError(f"Unknown Hanabi partner {name!r}; expected one of {sorted(PARTNERS)}")
    if name in RULES:
        return PARTNERS[name](seed=seed)
    return PARTNERS[name]()
