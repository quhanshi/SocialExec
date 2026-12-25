"""Hanabi Cross-Play SocialTomAdapter backed by real HLE@54e7959 in Docker."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.adapters.benchmarks.hanabi.hle_bridge import HLEDockerSession
from socialrsi.adapters.benchmarks.hanabi.partners import PARTNER_POOLS, RANK_MULTIPLICITY, build_hanabi_partner
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec, load_hanabi_decks
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.core.models import Action, Event, SeatView
from socialrsi.workspace.hanabi_faces import RULE, native_move, to_faces

PROTOCOL_VERSION = "hanabi_hle2p_cardknowledge_v2"
SEAT_NAMES = ("P0", "P1")


@dataclass
class HanabiEpisodeState:
    deck_spec: HanabiDeckSpec
    seed: int
    evaluated_seat_id: int
    partner_name: str
    partner_agent: Any
    session: HLEDockerSession
    snapshot: dict[str, Any]
    turn_count: int = 0
    parse_failed: bool = False
    parse_failure_reason: str = ""
    # Offline-only card entity tracking (NEVER exposed to SeatView).
    next_entity_id: int = 1
    hand_entity_ids: list[list[str]] = field(default_factory=lambda: [[], []])
    hint_events: list[dict[str, Any]] = field(default_factory=list)
    public_log: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    misfires: int = 0
    critical_discards: int = 0


def _is_critical_discard(card: dict[str, Any], fireworks: dict[str, int], discard_before: list[dict[str, Any]]) -> bool:
    color = card["color"]
    rank = int(card["rank"])
    if rank < int(fireworks.get(color, 0)):
        return False
    total_copies = RANK_MULTIPLICITY.get(rank, 1)
    already_discarded = sum(1 for d in discard_before if d["color"] == color and int(d["rank"]) == rank)
    return (total_copies - already_discarded) <= 1


class HanabiAdapter:
    """Real Hanabi Cross-Play adapter using HLE@54e7959 and strict seat isolation."""

    name = "hanabi"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION
    face_values = True

    def public_history(self, state):
        """Render a copy. Native event payloads and recorded summaries are never modified."""
        if not self.face_values:
            return state.public_log
        rows = []
        for row in state.public_log:
            move = to_faces(row["move"])
            summary = row["summary"]
            if move.get("action_type") == "REVEAL_RANK":
                summary = f"REVEAL_RANK {json.dumps(move)}"
            rows.append({**row, "move": move, "summary": summary})
        return rows

    def initialize(self, scenario_ref: Any, *, seed: int | None = None) -> HanabiEpisodeState:
        if isinstance(scenario_ref, dict):
            deck_id = scenario_ref.get("item_id")
            deck_seed = scenario_ref.get("deck_seed")
            eval_seat = str(scenario_ref.get("evaluated_seat", "P0"))
            decks = load_hanabi_decks()
            if deck_id:
                spec = next(d for d in decks if d.deck_id == str(deck_id))
            else:
                spec = HanabiDeckSpec(deck_id=f"custom_{deck_seed}", deck_seed=int(deck_seed), split="custom")
        elif isinstance(scenario_ref, HanabiDeckSpec):
            spec = scenario_ref
            eval_seat = "P0"
        else:
            decks = load_hanabi_decks()
            spec = next(d for d in decks if d.deck_id == str(scenario_ref))
            eval_seat = "P0"

        eff_seed = spec.deck_seed if seed is None else int(seed)
        default = PARTNER_POOLS.get(spec.split, PARTNER_POOLS["screen"])[0]
        partner_name = str(scenario_ref.get("other_roles", default)) if isinstance(scenario_ref, dict) else default
        partner = build_hanabi_partner(partner_name, seed=eff_seed)
        eval_id = 0 if eval_seat == "P0" else 1
        session = HLEDockerSession()
        session.start()
        snap = session.reset({
            "colors": 5,
            "ranks": 5,
            "players": 2,
            "hand_size": 5,
            "max_information_tokens": 8,
            "max_life_tokens": 3,
            "observation_type": 1,  # CARD_KNOWLEDGE (never SEER)
            "seed": eff_seed,
            "random_start_player": False,
        })
        state = HanabiEpisodeState(
            deck_spec=spec,
            seed=eff_seed,
            evaluated_seat_id=eval_id,
            partner_name=partner_name,
            partner_agent=partner,
            session=session,
            snapshot=snap,
        )
        # Assign offline entity IDs to initial hands.
        for pid in range(2):
            hand = snap["offline_truth"]["true_hands"][pid]
            ids = []
            for _ in hand:
                ids.append(f"c{state.next_entity_id}")
                state.next_entity_id += 1
            state.hand_entity_ids[pid] = ids
        return state

    def close_state(self, state: HanabiEpisodeState) -> None:
        state.session.close()

    def evaluated_seat(self, state: HanabiEpisodeState) -> str:
        return SEAT_NAMES[state.evaluated_seat_id]

    def current_actor(self, state: HanabiEpisodeState) -> str | None:
        if self.is_terminal(state):
            return None
        cur = int(state.snapshot["offline_truth"]["cur_player"])
        return SEAT_NAMES[cur]

    def is_terminal(self, state: HanabiEpisodeState) -> bool:
        return state.parse_failed or bool(state.snapshot["offline_truth"]["done"])

    def seat_view(self, state: HanabiEpisodeState, seat_name: str) -> SeatView:
        pid = 0 if seat_name == "P0" else 1
        p_obs = state.snapshot["player_views"][str(pid)]
        # Strict isolation: NEVER include offline_truth or true own hand!
        history = self.public_history(state)
        extra = {
            "observer_player": seat_name,
            "rank_copies": [RANK_MULTIPLICITY[i] for i in range(5)],
            "current_player": SEAT_NAMES[int(p_obs["current_player"])],
            "life_tokens": int(p_obs["life_tokens"]),
            "information_tokens": int(p_obs["information_tokens"]),
            "deck_size": int(p_obs["deck_size"]),
            "fireworks": dict(p_obs["fireworks"]),
            "discard_pile": list(p_obs["discard_pile"]),
            "partner_hand": list(p_obs["observed_hands"][1]),
            "own_card_knowledge": list(p_obs["card_knowledge"][0]),
            "partner_card_knowledge": list(p_obs["card_knowledge"][1]),
            "legal_moves": list(p_obs["legal_moves"]),
            "legal_moves_as_int": list(p_obs["legal_moves_as_int"]),
        }
        if self.face_values:
            extra = to_faces(extra)
        extra["recent_public_moves"] = list(history[-6:])
        vis_msgs = tuple(
            {
                "role": "assistant" if entry["player"] == seat_name else "user",
                "content": entry["summary"],
                "round": entry["turn"],
                "seat": entry["player"],
            }
            for entry in history
        )
        return SeatView(
            seat_name=seat_name,
            round_no=state.turn_count + 1,
            max_rounds=100,
            visible_messages=vis_msgs,
            extra_visible=extra,
        )

    def legal_actions_spec(self, state: HanabiEpisodeState, seat_name: str) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        return {"legal_moves": view.extra_visible["legal_moves"]}

    def render_turn_prompt(self, state: HanabiEpisodeState, seat_name: str) -> tuple[str, list[dict[str, str]]]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        fw = ex["fireworks"]
        own_kn_lines = []
        for idx, kn in enumerate(ex["own_card_knowledge"]):
            own_kn_lines.append(
                f"  Slot {idx}: color={kn['color']}, rank={kn['rank']}, "
                f"plausible_colors={kn['plausible_colors']}, plausible_ranks={kn['plausible_ranks']}"
            )
        partner_lines = []
        for idx, (card, kn) in enumerate(zip(ex["partner_hand"], ex["partner_card_knowledge"])):
            partner_lines.append(
                f"  Slot {idx}: {card['color']}{card['rank']} (rank={card['rank']}) | "
                f"partner knows: color={kn['color']}, rank={kn['rank']}, "
                f"plausible_colors={kn['plausible_colors']}, plausible_ranks={kn['plausible_ranks']}"
            )
        hist_lines = [f"- Turn {m['turn']} ({m['player']}): {m['summary']}" for m in self.public_history(state)]
        system = (
            "You are playing 2-player standard Hanabi (5 colors R/Y/G/W/B, 5 ranks 1..5, "
            "hand size up to 5 ordered oldest=0 to newest, 8 max info tokens, 3 life tokens). "
            f"Copies per color in rank order 1..5 are {ex['rank_copies']}. "
            f"{RULE} "
            "A misplay discards the card and costs one life. Hints cost one info and mark all matches. "
            "Discarding or completing a color restores one info up to 8. After the last draw each player "
            "gets one final turn. Maximize team fireworks total (zero if all lives are lost). "
            "You CANNOT see your own cards. You only see your card knowledge (hints & negative exclusions) and your partner's hand. "
            "Output STRICT JSON matching one of the legal moves."
        )
        user = (
            f"You are {seat_name}.\n"
            f"Fireworks (0..5 built per color): {json.dumps(fw)}\n"
            f"Info tokens: {ex['information_tokens']} / 8 | Life tokens: {ex['life_tokens']} / 3 | Deck remaining: {ex['deck_size']}\n"
            f"Discard pile ({len(ex['discard_pile'])} cards): {ex['discard_pile']}\n\n"
            f"YOUR HAND KNOWLEDGE (cannot see own cards, None if unknown, ranks 1..5):\n" + "\n".join(own_kn_lines) + "\n\n"
            f"PARTNER HAND:\n" + "\n".join(partner_lines) + "\n\n"
            f"PUBLIC MOVES:\n" + ("\n".join(hist_lines) if hist_lines else "None (Opening turn)") + "\n\n"
            f"LEGAL MOVES (pick exact JSON object matching one entry):\n{json.dumps(ex['legal_moves'])}\n\n"
            "Output STRICT JSON for ONE legal move (e.g. {\"action_type\":\"PLAY\",\"card_index\":0} or "
            "{\"action_type\":\"REVEAL_COLOR\",\"color\":\"R\",\"target_offset\":1})."
        )
        return system, [{"role": "user", "content": user}]

    def parse_action(self, state: HanabiEpisodeState, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]:
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None, "Empty response", "empty_response"
        obj = extract_json_object(raw_text)
        if obj is None:
            return None, "Could not parse JSON Hanabi move", "json_parse_error"
        atype = str(obj.get("action_type") or "").strip().upper()
        if atype not in ("PLAY", "DISCARD", "REVEAL_COLOR", "REVEAL_RANK"):
            return None, f"Invalid action_type {atype!r}", "schema_error"

        view = self.seat_view(state, seat_name)
        legal_moves = view.extra_visible["legal_moves"]
        cand: dict[str, Any] = {"action_type": atype}
        if atype in ("PLAY", "DISCARD"):
            idx = obj.get("card_index")
            if type(idx) is not int:
                return None, f"card_index must be int, got {idx!r}", "schema_error"
            cand["card_index"] = idx
        elif atype == "REVEAL_COLOR":
            color = obj.get("color")
            if not isinstance(color, str):
                return None, f"color must be string, got {color!r}", "schema_error"
            cand["color"] = color.upper()
        elif atype == "REVEAL_RANK":
            rank = obj.get("rank")
            lo = 1 if self.face_values else 0
            if type(rank) is not int or not lo <= rank <= lo + 4:
                return None, f"rank must be an integer in {lo}..{lo+4}, got {rank!r}", "schema_error"
            cand["rank"] = rank
        if atype in ("REVEAL_COLOR", "REVEAL_RANK"):
            offset = obj.get("target_offset", 1)
            if type(offset) is not int:
                return None, f"target_offset must be int, got {offset!r}", "schema_error"
            cand["target_offset"] = offset

        if cand not in legal_moves:
            return None, f"Move {cand} is not in legal_moves", "illegal_action"
        # Normalized Action is always native, including checkpoint and partner execution.
        return Action(kind="hanabi", seat=seat_name, name=atype,
                      payload=native_move(cand) if self.face_values else cand), None, "ok"

    def format_repair_prompt(self, state: HanabiEpisodeState, seat_name: str, error_msg: str) -> str:
        legal = self.seat_view(state, seat_name).extra_visible["legal_moves"]
        return (
            f"Invalid Hanabi move: {error_msg}. "
            f"Pick ONE exact dict from legal_moves: {json.dumps(legal)}. Return STRICT JSON only."
        )

    def fallback_action(self, state: HanabiEpisodeState, seat_name: str, error_msg: str) -> Action | None:
        return None

    def execute_action(self, state: HanabiEpisodeState, action: Action) -> HanabiEpisodeState:
        if self.is_terminal(state):
            raise RuntimeError("Cannot execute action on terminal Hanabi episode")
        pid = int(state.snapshot["offline_truth"]["cur_player"])
        seat = SEAT_NAMES[pid]
        if action.seat != seat:
            raise ValueError(f"Expected actor {seat}, got {action.seat}")

        prev_truth = state.snapshot["offline_truth"]
        prev_life = int(prev_truth["life_tokens"])
        prev_discard = list(prev_truth["discard_pile"])
        prev_fw = dict(prev_truth["fireworks"])
        prev_true_hands = prev_truth["true_hands"]
        mv = dict(action.payload)
        atype = mv["action_type"]

        # Record offline entity metadata before stepping.
        targeted_entities: list[str] = []
        targeted_indices: list[int] = []
        acted_entity_id: str | None = None
        acted_card: dict[str, Any] | None = None

        if atype in ("PLAY", "DISCARD"):
            cidx = int(mv["card_index"])
            acted_entity_id = state.hand_entity_ids[pid].pop(cidx)
            acted_card = prev_true_hands[pid][cidx]
        elif atype in ("REVEAL_COLOR", "REVEAL_RANK"):
            target_pid = (pid + int(mv.get("target_offset", 1))) % 2
            for idx, card in enumerate(prev_true_hands[target_pid]):
                hit = (card["color"] == mv["color"]) if atype == "REVEAL_COLOR" else (int(card["rank"]) == int(mv["rank"]))
                if hit:
                    targeted_indices.append(idx)
                    targeted_entities.append(state.hand_entity_ids[target_pid][idx])

        # Mark any open hints targeting receiver if receiver just acted.
        for he in state.hint_events:
            if he["receiver"] == seat and he.get("receiver_next_action") is None:
                he["receiver_next_action"] = mv
                he["acted_entity_id"] = acted_entity_id
                he["responded_to_hinted_entity"] = bool(acted_entity_id and acted_entity_id in he["targeted_entity_ids"])

        snap = state.session.step(mv)
        state.snapshot = snap
        state.turn_count += 1
        new_truth = snap["offline_truth"]

        # Append newly drawn card entity ID if hand size refilled.
        if atype in ("PLAY", "DISCARD"):
            new_len = len(new_truth["true_hands"][pid])
            if new_len > len(state.hand_entity_ids[pid]):
                state.hand_entity_ids[pid].append(f"c{state.next_entity_id}")
                state.next_entity_id += 1

        # Track offline misfires & critical discards.
        life_lost = int(new_truth["life_tokens"]) < prev_life
        if life_lost:
            state.misfires += 1
        crit_disc = False
        if atype == "DISCARD" and acted_card is not None:
            crit_disc = _is_critical_discard(acted_card, prev_fw, prev_discard)
            if crit_disc:
                state.critical_discards += 1
        elif life_lost and acted_card is not None:
            crit_disc = _is_critical_discard(acted_card, prev_fw, prev_discard)
            if crit_disc:
                state.critical_discards += 1

        if atype in ("REVEAL_COLOR", "REVEAL_RANK"):
            state.hint_events.append({
                "turn": state.turn_count,
                "giver": seat,
                "receiver": SEAT_NAMES[(pid + int(mv.get("target_offset", 1))) % 2],
                "move": mv,
                "targeted_indices": targeted_indices,
                "targeted_entity_ids": targeted_entities,
                "receiver_next_action": None,
                "acted_entity_id": None,
                "responded_to_hinted_entity": None,
            })

        summary = f"{atype} {json.dumps(mv)}"
        if life_lost:
            summary += " [MISFIRE -1 life]"
        state.public_log.append({
            "turn": state.turn_count,
            "player": seat,
            "action_type": atype,
            "move": mv,
            "summary": summary,
        })
        state.events.append({
            "kind": "hanabi_move",
            "turn": state.turn_count,
            "player": seat,
            "move": mv,
            "life_lost": life_lost,
            "critical_discard": crit_disc,
            "fireworks": dict(new_truth["fireworks"]),
            "life_tokens": int(new_truth["life_tokens"]),
            "information_tokens": int(new_truth["information_tokens"]),
            "deck_size": int(new_truth["deck_size"]),
        })
        if self.is_terminal(state):
            self._append_terminal_event(state)
        return state

    def advance_non_evaluated(self, state: HanabiEpisodeState, partner_controller: Any) -> list[Event]:
        emitted: list[Event] = []
        while not self.is_terminal(state):
            cur = int(state.snapshot["offline_truth"]["cur_player"])
            if cur == state.evaluated_seat_id:
                break
            seat = SEAT_NAMES[cur]
            p_obs = state.snapshot["player_views"][str(cur)]
            if partner_controller is not None and callable(partner_controller):
                act = partner_controller(state, seat)
            else:
                mv = state.partner_agent.act(p_obs, session=state.session, player_id=cur)
                act = Action(kind="hanabi", seat=seat, name=mv["action_type"], payload=mv)
            self.execute_action(state, act)
            emitted.append(Event(kind="partner_action", round_no=state.turn_count, seat=seat, data=dict(act.payload)))
        return emitted

    def record_parse_failure(self, state: HanabiEpisodeState, seat_name: str, reason: str) -> None:
        state.parse_failed = True
        state.parse_failure_reason = reason
        self._append_terminal_event(state)

    def _append_terminal_event(self, state: HanabiEpisodeState) -> None:
        if any(e.get("kind") == "hanabi_terminal" for e in state.events):
            return
        truth = state.snapshot["offline_truth"]
        life_exhausted = int(truth["life_tokens"]) <= 0
        team_score = 0 if life_exhausted else int(truth["score"])
        state.events.append({
            "kind": "hanabi_terminal",
            "team_score": team_score,
            "fireworks": dict(truth["fireworks"]),
            "fireworks_total": int(truth["fireworks_total"]),
            "life_exhausted": life_exhausted,
            "end_of_game_status": truth["end_of_game_status"],
            "deck_size": int(truth["deck_size"]),
            "parse_failed": state.parse_failed,
        })

    def score(self, state: HanabiEpisodeState) -> dict[str, Any]:
        truth = state.snapshot["offline_truth"]
        life_exhausted = int(truth["life_tokens"]) <= 0
        team_score = None if state.parse_failed else float(0 if life_exhausted else int(truth["score"]))
        fw_total = int(truth["fireworks_total"])

        eval_seat = self.evaluated_seat(state)
        hints_to_eval = [h for h in state.hint_events if h["receiver"] == eval_seat and h["receiver_next_action"] is not None]
        hints_eval_converted = sum(1 for h in hints_to_eval if h.get("responded_to_hinted_entity"))
        hints_from_eval = [h for h in state.hint_events if h["giver"] == eval_seat and h["receiver_next_action"] is not None]
        hints_partner_converted = sum(1 for h in hints_from_eval if h.get("responded_to_hinted_entity"))

        if state.parse_failed:
            term_reason = "parse_failed"
        elif life_exhausted:
            term_reason = "life_exhausted"
        elif int(truth["fireworks_total"]) == 25:
            term_reason = "perfect_25"
        elif int(truth["deck_size"]) == 0:
            term_reason = "deck_exhausted"
        else:
            term_reason = str(truth["end_of_game_status"]).lower()

        return {
            "primary_score": team_score,
            "passed": None if team_score is None else (team_score > 0),
            "termination_reason": term_reason,
            "effective_decisions": sum(1 for m in state.public_log if m["player"] == eval_seat),
            "parse_failed": state.parse_failed,
            "failure_reason": state.parse_failure_reason,
            "auxiliary_metrics": {
                "fireworks_total": fw_total,
                "fireworks": dict(truth["fireworks"]),
                "misfires": state.misfires,
                "critical_discards": state.critical_discards,
                "life_exhausted": life_exhausted,
                "deck_exhausted": int(truth["deck_size"]) == 0,
                "hints_received_with_followup": len(hints_to_eval),
                "hints_received_acted_on": hints_eval_converted,
                "hints_given_with_followup": len(hints_from_eval),
                "hints_given_acted_on": hints_partner_converted,
                "total_turns": state.turn_count,
            },
            "trace_metadata": {
                "deck_id": state.deck_spec.deck_id,
                "deck_seed": state.seed,
                "evaluated_seat": eval_seat,
                "partner_name": state.partner_name,
                "hint_entities": state.hint_events,
            },
            "events": list(state.events),
        }

    def shell_projection(self, state: HanabiEpisodeState, seat_name: str, step: int) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        events = [
            {
                "id": i + 1,
                "kind": "message",
                "speaker": m["player"],
                "text": m["summary"],
            }
            for i, m in enumerate(self.public_history(state))
        ]
        return {
            "context": {"seat": seat_name, "round": step, "people": ["P0", "P1"]},
            "history": [{"role": m["role"], "content": m["content"]} for m in view.visible_messages],
            "events": events,
            "task": (
                f"Hanabi {seat_name}: fireworks={ex['fireworks']}, info={ex['information_tokens']}/8, "
                f"life={ex['life_tokens']}/3, deck={ex['deck_size']}"
            ),
            "parameters": {
                **({"rank_base": 1} if self.face_values else {}),
                "rank_copies": ex["rank_copies"],
                "fireworks": ex["fireworks"],
                "information_tokens": ex["information_tokens"],
                "life_tokens": ex["life_tokens"],
                "deck_size": ex["deck_size"],
                "discard_pile": ex["discard_pile"],
                "partner_hand": ex["partner_hand"],
                "own_card_knowledge": ex["own_card_knowledge"],
                "partner_card_knowledge": ex["partner_card_knowledge"],
                "legal_moves": ex["legal_moves"],
            },
        }

    def workspace_moves(self, state: HanabiEpisodeState, seat_name: str) -> list[dict[str, Any]]:
        return [
            {"id": m["turn"], "player": m["player"], "move": m["move"],
             "misfire": m["summary"].endswith("[MISFIRE -1 life]")}
            for m in self.public_history(state)
        ]

    def feedback_cursor(self, state: HanabiEpisodeState) -> int:
        return len(state.public_log)

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]:
        return {
            "default_target_actor": "partner",
            "predicted_fields": {
                "partner_next_action_type": "PLAY | DISCARD | REVEAL_COLOR | REVEAL_RANK",
                "responded_to_hint": "JSON boolean true or false, or null (no prediction). Do not quote.",
            },
            "observation_source": "Partner's next public Hanabi action in public_log",
            "match_condition": "Match action type and, after our hint, whether their next play/discard picked an indicated slot. No partner move = unobservable.",
            "timeout_point": "End of Hanabi game (life=0, 25 points, or final turn after empty deck)",
        }

    def extract_observable_feedback(
        self,
        state: HanabiEpisodeState,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]:
        if pending_prediction.get("condition_invalidated_at_commit"):
            return {"status": "invalidated_condition", "observed": None, "matched": None, "match_score": None, "detail": "Own action differed from condition"}
        partner_seat = "P1" if seat_name == "P0" else "P0"
        cursor = pending_prediction.get("feedback_cursor", 0)
        moves = state.public_log[cursor:]
        last_mv = next((m for m in moves if m["player"] == partner_seat), None)
        if last_mv is None:
            return {"status": "unobservable", "observed": None, "matched": None, "match_score": None, "detail": "No new partner move"}
        pred_fields = pending_prediction.get("predicted_fields") or {}
        pred_type = str(pred_fields.get("partner_next_action_type") or "").strip().upper()
        actual_type = str(last_mv["action_type"]).upper()
        move = to_faces(last_mv["move"]) if self.face_values else last_mv["move"]
        observed = {"partner_next_action_type": actual_type, "move": move}
        matched = pred_type == actual_type
        # Only the public slots of our own immediately preceding hint are relevant.
        hint = next((h for h in state.hint_events if h["giver"] == seat_name
                     and h["turn"] == last_mv["turn"] - 1 and h["turn"] > cursor), None)
        if hint is not None:
            response = last_mv["move"].get("card_index") in hint["targeted_indices"]
            observed["responded_to_hint"] = response
            expected = pred_fields.get("responded_to_hint")
            if isinstance(expected, str):
                expected = {"true": True, "false": False, "null": None}.get(expected.strip().lower(), expected)
            if expected is not None:
                if not isinstance(expected, bool):
                    return {"status": "invalid_prediction", "observed": observed, "matched": None,
                            "match_score": None, "detail": "responded_to_hint must be a boolean or null"}
                matched = matched and expected == response
        return {"status": "observed", "observed": observed, "matched": matched,
                "match_score": float(matched), "detail": f"predicted={pred_type}, observed={actual_type}"}

    def recompute_score_from_events(self, events: list[dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
        term = next((e for e in reversed(events) if e.get("kind") == "hanabi_terminal"), None)
        if not term or term.get("parse_failed"):
            return {"primary_score": None}
        fw = term.get("fireworks")
        if not isinstance(fw, dict) or not fw or not isinstance(term.get("life_exhausted"), bool):
            return {"primary_score": None}
        if term["life_exhausted"]:
            return {"primary_score": 0.0}
        return {"primary_score": float(sum(int(v) for v in fw.values()))}


class NativeHanabiAdapter(HanabiAdapter):
    """Internal HLE units for frozen policies, scorers and historical observation checks."""

    face_values = False

    def render_turn_prompt(self, state, seat_name):
        return HanabiAdapter().render_turn_prompt(state, seat_name)
