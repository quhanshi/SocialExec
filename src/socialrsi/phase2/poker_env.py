"""OpenSpiel-backed Kuhn and Leduc Hold'em deterministic environments, observations, and parsers."""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any

import pyspiel

CARD_NAMES = {
    "kuhn_poker": {0: "J", 1: "Q", 2: "K"},
    "leduc_poker": {0: "Js", 1: "Jh", 2: "Qs", 3: "Qh", 4: "Ks", 5: "Kh"},
}
RANK_NAMES = {
    "kuhn_poker": {0: "J", 1: "Q", 2: "K"},
    "leduc_poker": {0: "J", 1: "J", 2: "Q", 3: "Q", 4: "K", 5: "K"},
}

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
INF_PRIVATE_RE = re.compile(r"\[Private:\s*(\d+)\]")
INF_PUBLIC_RE = re.compile(r"\[Public:\s*(\d+)\]")
INF_ROUND_RE = re.compile(r"\[Round\s*(\d+)\]")
INF_POT_RE = re.compile(r"\[Pot:\s*(\d+)\]")
INF_MONEY_RE = re.compile(r"\[Money:\s*(\d+)\s+(\d+)\]")
INF_R1_RE = re.compile(r"\[Round1:\s*([^\]]*)\]")
INF_R2_RE = re.compile(r"\[Round2:\s*([^\]]*)\]")


@dataclass(frozen=True)
class PokerDeal:
    """Deterministic card deal sequence for one hand."""

    hand_idx: int
    p0_card: int
    p1_card: int
    board_card: int | None = None

    def swapped(self) -> PokerDeal:
        """Return mirrored deal with seat cards swapped."""
        return PokerDeal(
            hand_idx=self.hand_idx,
            p0_card=self.p1_card,
            p1_card=self.p0_card,
            board_card=self.board_card,
        )


def load_poker_game(game_name: str = "leduc_poker") -> pyspiel.Game:
    """Load an OpenSpiel poker game."""
    if game_name not in ("kuhn_poker", "leduc_poker"):
        raise ValueError(f"Unsupported game_name: {game_name}")
    return pyspiel.load_game(game_name)


def sample_paired_deals(
    game_name: str,
    seed: int,
    n_hands: int,
    *,
    alternate_hero_seat: bool = True,
) -> list[tuple[PokerDeal, int]]:
    """Sample deterministic deals and hero seats `(deal, hero_seat)` for a match."""
    rng = random.Random(seed)
    n_cards = 3 if game_name == "kuhn_poker" else 6
    out: list[tuple[PokerDeal, int]] = []
    for h in range(n_hands):
        cards = rng.sample(range(n_cards), 2 if game_name == "kuhn_poker" else 3)
        deal = PokerDeal(
            hand_idx=h,
            p0_card=cards[0],
            p1_card=cards[1],
            board_card=None if game_name == "kuhn_poker" else cards[2],
        )
        hero_seat = (h % 2) if alternate_hero_seat else 0
        out.append((deal, hero_seat))
    return out


def apply_poker_deal(game: pyspiel.Game, deal: PokerDeal) -> pyspiel.State:
    """Create initial state and apply the two private chance cards."""
    state = game.new_initial_state()
    state.apply_action(deal.p0_card)
    state.apply_action(deal.p1_card)
    return state


def advance_chance_if_needed(state: pyspiel.State, deal: PokerDeal) -> None:
    """Apply the Round-2 board card chance outcome if state reached a chance node."""
    while not state.is_terminal() and state.is_chance_node():
        if deal.board_card is None:
            raise RuntimeError("Encountered chance node without board_card in deal")
        state.apply_action(deal.board_card)


def parse_leduc_infostate(infostate: str) -> dict[str, Any]:
    """Parse OpenSpiel Leduc information_state_string without touching any hidden state."""
    priv_m = INF_PRIVATE_RE.search(infostate)
    pub_m = INF_PUBLIC_RE.search(infostate)
    rnd_m = INF_ROUND_RE.search(infostate)
    pot_m = INF_POT_RE.search(infostate)
    mon_m = INF_MONEY_RE.search(infostate)
    r1_m = INF_R1_RE.search(infostate)
    r2_m = INF_R2_RE.search(infostate)

    priv_card = int(priv_m.group(1)) if priv_m else -1
    board_card = int(pub_m.group(1)) if pub_m else None
    rnd = int(rnd_m.group(1)) if rnd_m else 1
    pot = int(pot_m.group(1)) if pot_m else 2
    money = (int(mon_m.group(1)), int(mon_m.group(2))) if mon_m else (99, 99)

    r1_acts = [int(x) for x in r1_m.group(1).split()] if r1_m and r1_m.group(1).strip() else []
    r2_acts = [int(x) for x in r2_m.group(1).split()] if r2_m and r2_m.group(1).strip() else []
    cur_acts = r1_acts if rnd == 1 else r2_acts
    raises_in_round = sum(1 for a in cur_acts if a == 2)
    facing_bet = bool(cur_acts and cur_acts[-1] == 2)

    priv_rank = priv_card // 2 if priv_card >= 0 else -1
    board_rank = board_card // 2 if board_card is not None else None
    paired = board_rank is not None and priv_rank == board_rank

    return {
        "round": rnd,
        "private_card": priv_card,
        "private_rank": RANK_NAMES["leduc_poker"].get(priv_card, "?"),
        "private_rank_id": priv_rank,
        "board_card": board_card,
        "board_rank": RANK_NAMES["leduc_poker"].get(board_card, None) if board_card is not None else None,
        "board_rank_id": board_rank,
        "paired": paired,
        "pot": pot,
        "money": money,
        "r1_acts": r1_acts,
        "r2_acts": r2_acts,
        "cur_acts": cur_acts,
        "raises_in_round": raises_in_round,
        "facing_bet": facing_bet,
    }


def is_facing_bet(game_name: str, state: pyspiel.State, player: int) -> bool:
    """Return True if the current player faces an unmatched bet/raise."""
    if game_name == "kuhn_poker":
        hist = state.history()
        # After 2 chance cards, player acts facing bet iff action history is [1] or [0, 1]
        act_hist = hist[2:]
        return bool(act_hist and act_hist[-1] == 1)
    parsed = parse_leduc_infostate(state.information_state_string(player))
    return bool(parsed["facing_bet"])


def action_id_to_friendly(game_name: str, action_id: int, facing_bet: bool) -> str:
    """Map OpenSpiel integer action to standard poker verb."""
    if game_name == "kuhn_poker":
        if action_id == 0:
            return "fold" if facing_bet else "check"
        return "call" if facing_bet else "bet"
    if action_id == 0:
        return "fold"
    if action_id == 1:
        return "call" if facing_bet else "check"
    if action_id == 2:
        return "raise" if facing_bet else "bet"
    raise ValueError(f"Unknown Leduc action_id: {action_id}")


def get_legal_friendly_actions(game_name: str, state: pyspiel.State) -> list[str]:
    """Return ordered friendly legal action names for state's current player."""
    player = state.current_player()
    facing = is_facing_bet(game_name, state, player)
    return [action_id_to_friendly(game_name, a, facing) for a in state.legal_actions()]


def friendly_to_action_id(game_name: str, action_name: str, state: pyspiel.State) -> int | None:
    """Convert canonical friendly action string back into OpenSpiel legal action_id (or None if illegal)."""
    player = state.current_player()
    facing = is_facing_bet(game_name, state, player)
    for aid in state.legal_actions():
        if action_id_to_friendly(game_name, aid, facing) == action_name:
            return int(aid)
    return None


def _render_leduc_round_history(acts: list[int], start_seat: int = 0) -> str:
    if not acts:
        return "none"
    parts: list[str] = []
    facing = False
    for idx, aid in enumerate(acts):
        seat = (start_seat + idx) % 2
        verb = action_id_to_friendly("leduc_poker", aid, facing)
        parts.append(f"Seat {seat}: {verb}")
        if aid == 2:
            facing = True
    return " -> ".join(parts)


def format_poker_observation(
    game_name: str,
    state: pyspiel.State,
    hero_seat: int,
    *,
    hand_num: int | None = None,
) -> dict[str, Any]:
    """Serialize ONLY player-visible public & hero-private information (zero hidden-card leakage)."""
    infostate = state.information_state_string(hero_seat)
    legal = get_legal_friendly_actions(game_name, state)
    if game_name == "kuhn_poker":
        priv_card = int(state.history()[hero_seat])
        card_str = CARD_NAMES["kuhn_poker"][priv_card]
        act_hist = state.history()[2:]
        facing = bool(act_hist and act_hist[-1] == 1)
        hist_parts = []
        f = False
        for i, a in enumerate(act_hist):
            hist_parts.append(f"Seat {i % 2}: {action_id_to_friendly('kuhn_poker', a, f)}")
            if a == 1:
                f = True
        pot = 2 + sum(1 for a in act_hist if a == 1)
        prompt_text = (
            f"Game: Kuhn Poker (deck: J, Q, K; ante 1 chip; bet size 1 chip).\n"
            f"You are Seat {hero_seat} ({'acts first' if hero_seat == 0 else 'acts second'}).\n"
            f"Your private card: {card_str}\n"
            f"Pot: {pot} chips\n"
            f"Action history: {' -> '.join(hist_parts) if hist_parts else 'none'}\n"
            f"Facing bet: {'yes' if facing else 'no'}\n"
            f"Legal actions: {', '.join(legal)}"
        )
        return {
            "game": game_name,
            "hero_seat": hero_seat,
            "infostate": infostate,
            "private_card": card_str,
            "private_rank": card_str,
            "board_card": None,
            "round": 1,
            "pot": pot,
            "legal_actions": legal,
            "prompt_text": prompt_text,
        }

    parsed = parse_leduc_infostate(infostate)
    priv_str = CARD_NAMES["leduc_poker"][parsed["private_card"]]
    board_str = (
        CARD_NAMES["leduc_poker"][parsed["board_card"]]
        if parsed["board_card"] is not None
        else "None (Round 1)"
    )
    r1_txt = _render_leduc_round_history(parsed["r1_acts"])
    r2_txt = _render_leduc_round_history(parsed["r2_acts"])
    hand_hdr = f"Hand {hand_num}: " if hand_num is not None else ""
    to_call = 0
    if parsed["facing_bet"]:
        to_call = 2 if parsed["round"] == 1 else 4
    opp_seat = 1 - hero_seat
    paired_note = " (PAIR with board!)" if parsed["paired"] else ""
    prompt_text = (
        f"{hand_hdr}Game: 2-Player Leduc Hold'em "
        "(6-card deck: Js, Jh, Qs, Qh, Ks, Kh; 1-chip ante; R1 bet=2, R2 bet=4; max 2 raises/round).\n"
        f"You are Seat {hero_seat} ({'first to act each round' if hero_seat == 0 else 'second to act each round'}; "
        f"Opponent is Seat {opp_seat}).\n"
        f"Current Round: {parsed['round']} | Pot: {parsed['pot']} chips | "
        f"Cost to call: {to_call} chips\n"
        f"Remaining stacks: Seat 0={parsed['money'][0]}, Seat 1={parsed['money'][1]}\n"
        f"Your private card: {priv_str}{paired_note}\n"
        f"Public board card: {board_str}\n"
        f"Round 1 actions: {r1_txt}\n"
        f"Round 2 actions: {r2_txt}\n"
        f"Legal actions: {', '.join(legal)}"
    )
    return {
        "game": game_name,
        "hero_seat": hero_seat,
        "infostate": infostate,
        "private_card": priv_str,
        "private_rank": parsed["private_rank"],
        "board_card": board_str if parsed["board_card"] is not None else None,
        "board_rank": parsed["board_rank"],
        "paired": parsed["paired"],
        "round": parsed["round"],
        "pot": parsed["pot"],
        "to_call": to_call,
        "legal_actions": legal,
        "prompt_text": prompt_text,
    }


def _strip_code_fences(text: str) -> str:
    clean = THINK_TAG_RE.sub("", text).strip()
    if clean.startswith("```"):
        lines = clean.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        clean = "\n".join(lines).strip()
    return clean


def _extract_first_json_obj(text: str) -> dict[str, Any] | None:
    clean = _strip_code_fences(text)
    try:
        obj = json.loads(clean)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = clean.find("{")
    end = clean.rfind("}")
    if 0 <= start < end:
        snippet = clean[start : end + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def parse_poker_action(text: str | None, legal_actions: list[str]) -> dict[str, Any]:
    """Strictly parse structured poker action without silent guessing."""
    if not text or not text.strip():
        return {"action": None, "parse_status": "empty", "is_legal": False}

    obj = _extract_first_json_obj(text)
    raw_act: str | None = None
    parse_mode = "json"
    if obj and isinstance(obj.get("action"), str):
        raw_act = obj["action"].strip().lower()
    else:
        m = re.search(r'"action"\s*:\s*"([a-zA-Z]+)"', text)
        if not m:
            m = re.search(r"(?:final\s+answer|action)\s*[:\-]\s*(fold|check|call|bet|raise)\b", text, re.IGNORECASE)
        if m:
            raw_act = m.group(1).strip().lower()
            parse_mode = "regex"

    if raw_act is None:
        return {"action": None, "parse_status": "unparsed", "is_legal": False}

    # Normalize unambiguous poker synonyms ONLY if needed (no silent illegal conversion)
    if raw_act == "pass" and "check" in legal_actions:
        raw_act = "check"

    is_legal = raw_act in legal_actions
    return {
        "action": raw_act if is_legal else None,
        "raw_action": raw_act,
        "parse_status": "ok" if is_legal else "illegal_action",
        "parse_mode": parse_mode,
        "is_legal": is_legal,
    }


def parse_belief_json(text: str | None) -> dict[str, Any]:
    """Parse rank probability distribution {"J": pJ, "Q": pQ, "K": pK} cleanly."""
    if not text or not text.strip():
        return {"probs": None, "parse_status": "empty"}
    obj = _extract_first_json_obj(text)
    if not obj:
        return {"probs": None, "parse_status": "unparsed"}

    # Accept nested {"rank_probs": {...}} or top-level {"J": ..., "Q": ..., "K": ...}
    src = obj.get("rank_probs") if isinstance(obj.get("rank_probs"), dict) else obj
    raw_vals: dict[str, float] = {}
    for rank in ("J", "Q", "K"):
        val = src.get(rank)
        if val is None:
            val = src.get(rank.lower())
        if val is None:
            return {"probs": None, "parse_status": "missing_rank"}
        try:
            fval = float(val)
        except (TypeError, ValueError):
            return {"probs": None, "parse_status": "non_numeric"}
        if fval < 0.0:
            return {"probs": None, "parse_status": "negative_prob"}
        raw_vals[rank] = fval

    total = sum(raw_vals.values())
    if total <= 0.0:
        return {"probs": None, "parse_status": "zero_sum"}

    norm = {k: v / total for k, v in raw_vals.items()}
    return {
        "probs": norm,
        "raw_sum": total,
        "parse_status": "ok",
        "extra_response_prob": src.get("opp_aggression_prob"),
    }
