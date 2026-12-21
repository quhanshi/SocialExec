"""Colored Trails SocialTomAdapter wrapping upstream Game_ct and ToM0/1/2."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.adapters.benchmarks.ct.splits import CTBoardSpec, load_ct_boards
from socialrsi.adapters.benchmarks.ct.upstream import COLOR_NAMES, GOAL_COORDS, load_upstream_modules
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.core.models import Action, Event, SeatView

PROTOCOL_VERSION = "ct_upstream_100turns_v2"
MAX_ACTIONS = 100
SEAT_NAMES = ("P0", "P1")


@dataclass
class CTEpisodeState:
    board_spec: CTBoardSpec
    seed: int
    evaluated_seat_id: int
    opponent_type: str  # "ToM0" | "ToM1" | "ToM2"
    game: Any
    opponent_agent: Any
    initial_utilities: tuple[int, int]
    actions_count: int = 0
    current_player: int = 0
    incoming_offer: int | None = None
    agreement_reached: bool = False
    withdrew: bool = False
    withdrew_by: int | None = None
    timed_out_100: bool = False
    parse_failed: bool = False
    parse_failure_reason: str = ""
    final_chips: list[int] = field(default_factory=list)
    public_history: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    invalid_proposal_attempts: int = 0


def _format_chips(chips: list[int] | tuple[int, ...]) -> str:
    return ", ".join(f"{COLOR_NAMES[i]}:{int(chips[i])}" for i in range(len(COLOR_NAMES)))


def _format_board(board: tuple[tuple[int, ...], ...], goal_r: int, goal_c: int) -> str:
    header = "     " + "   ".join(f"{c:^8}" for c in range(5))
    lines = [header]
    for r in range(5):
        cells = []
        for c in range(5):
            name = "[Start]" if (r == 2 and c == 2) else COLOR_NAMES[board[r][c]]
            if r == goal_r and c == goal_c:
                name = f"*{name}*"
            cells.append(f"{name:^8}")
        lines.append(f"{r}:  " + "   ".join(cells))
    return "\n".join(lines)


class ColoredTrailsAdapter:
    """Real Colored Trails engine adapter with strict seat isolation and upstream parity."""

    name = "ct"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION

    def initialize(self, scenario_ref: Any, *, seed: int = 0) -> CTEpisodeState:
        mods = load_upstream_modules()
        Game_ct = mods["Game_ct"]
        Agent_ct = mods["Agent_ct"]

        if isinstance(scenario_ref, dict):
            board_idx = scenario_ref.get("board_index")
            board_id = scenario_ref.get("item_id")
            eval_seat = str(scenario_ref.get("evaluated_seat", "P0"))
            opp_type = str(scenario_ref.get("other_roles", "ToM0"))
            boards = load_ct_boards()
            if board_idx is not None:
                spec = next(b for b in boards if b.board_index == int(board_idx))
            else:
                spec = next(b for b in boards if b.board_id == str(board_id))
        elif isinstance(scenario_ref, CTBoardSpec):
            spec = scenario_ref
            eval_seat = "P0"
            opp_type = "ToM0"
        else:
            boards = load_ct_boards()
            spec = next(b for b in boards if b.board_id == str(scenario_ref))
            eval_seat = "P0"
            opp_type = "ToM0"

        eval_id = 0 if eval_seat == "P0" else 1
        opp_id = 1 - eval_id
        if opp_type not in ("ToM0", "ToM1", "ToM2"):
            raise ValueError(f"Unsupported CT opponent type: {opp_type!r}")
        opp_order = int(opp_type.replace("ToM", ""))

        # Fresh Game_ct and Agent_ct instances per episode (resetting priors cleanly).
        game = Game_ct()
        game.load_setting(
            [list(r) for r in spec.board],
            list(spec.chips1),
            list(spec.chips2),
            spec.location1,
            spec.location2,
        )
        u0 = int(game.utility_function[game.locations[0]][game.chip_sets[0]])
        u1 = int(game.utility_function[game.locations[1]][game.chip_sets[1]])

        opp_agent = Agent_ct(opp_order, opp_id, learning_speed=0.8, debug=False)
        opp_agent.init(game, opp_id)

        return CTEpisodeState(
            board_spec=spec,
            seed=seed,
            evaluated_seat_id=eval_id,
            opponent_type=opp_type,
            game=game,
            opponent_agent=opp_agent,
            initial_utilities=(u0, u1),
            final_chips=[int(game.chip_sets[0]), int(game.chip_sets[1])],
        )

    def evaluated_seat(self, state: CTEpisodeState) -> str:
        return SEAT_NAMES[state.evaluated_seat_id]

    def current_actor(self, state: CTEpisodeState) -> str | None:
        if self.is_terminal(state):
            return None
        return SEAT_NAMES[state.current_player]

    def is_terminal(self, state: CTEpisodeState) -> bool:
        return (
            state.parse_failed
            or state.agreement_reached
            or state.withdrew
            or state.timed_out_100
            or state.actions_count >= MAX_ACTIONS
        )

    def seat_view(self, state: CTEpisodeState, seat_name: str) -> SeatView:
        pid = 0 if seat_name == "P0" else 1
        mods = load_upstream_modules()
        Game_ct = mods["Game_ct"]
        game = state.game
        my_chips = [int(x) for x in Game_ct.convert_code(game.chip_sets[pid], game.bin_max)]
        opp_chips = [int(x) for x in Game_ct.convert_code(game.chip_sets[1 - pid], game.bin_max)]
        total_pool = [m + o for m, o in zip(my_chips, opp_chips)]
        goal_idx = int(game.locations[pid])
        goal_rc = list(GOAL_COORDS[goal_idx])
        incoming_vec = (
            [int(x) for x in Game_ct.convert_code(state.incoming_offer, game.bin_max)]
            if state.incoming_offer is not None
            else None
        )
        can_accept = state.actions_count > 0 and state.incoming_offer is not None and state.current_player == pid
        visible_hist = tuple(
            {
                "role": "assistant" if h["player"] == seat_name else "user",
                "content": h["summary"],
                "round": h["action_idx"],
                "seat": h["player"],
            }
            for h in state.public_history
        )
        return SeatView(
            seat_name=seat_name,
            round_no=state.actions_count + 1,
            max_rounds=MAX_ACTIONS,
            visible_messages=visible_hist,
            extra_visible={
                "player": seat_name,
                "board": [list(r) for r in state.board_spec.board],
                "color_names": list(COLOR_NAMES),
                "own_goal": goal_rc,
                "own_initial_chips": my_chips,
                "opponent_initial_chips": opp_chips,
                "total_chip_pool": total_pool,
                "own_initial_utility": int(state.initial_utilities[pid]),
                "incoming_offer_for_me": incoming_vec,
                "can_accept": can_accept,
                "actions_elapsed": state.actions_count,
                "max_actions": MAX_ACTIONS,
                "public_history": [dict(h) for h in state.public_history],
            },
        )

    def legal_actions_spec(self, state: CTEpisodeState, seat_name: str) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        allowed = ["propose", "accept", "withdraw"] if view.extra_visible["can_accept"] else ["propose", "withdraw"]
        return {
            "allowed_actions": allowed,
            "total_chip_pool": view.extra_visible["total_chip_pool"],
            "offer_length": 5,
            "offer_semantics": "Total chips YOU will hold after deal; opponent receives total_chip_pool - offer.",
        }

    def render_turn_prompt(self, state: CTEpisodeState, seat_name: str) -> tuple[str, list[dict[str, str]]]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        goal_r, goal_c = ex["own_goal"]
        board_str = _format_board(tuple(tuple(r) for r in ex["board"]), goal_r, goal_c)
        hist_lines = [
            f"- Action {h['action_idx']} ({h['player']}): {h['summary']}"
            for h in ex["public_history"]
        ]
        hist_str = "\n".join(hist_lines) if hist_lines else "None (Opening turn of negotiation)"
        if ex["can_accept"]:
            status = (
                f"Current offer on the table (total chips YOU will hold): {_format_chips(ex['incoming_offer_for_me'])} "
                f"({ex['incoming_offer_for_me']}).\n"
                'Allowed actions: "propose", "accept", or "withdraw".'
            )
        else:
            status = (
                "It is the opening turn of the negotiation. You cannot accept on the opening turn.\n"
                'Allowed actions: "propose" or "withdraw".'
            )

        system = (
            "You are playing Colored Trails (5x5 board, 5 chip colors: White, Black, Magenta, Gray, Yellow). "
            "Start at (row 2, column 2), zero-based. Move one square orthogonally, paying one chip "
            "of the entered color, including the goal. You may stop anywhere. Use the best reachable "
            "utility (+100 per net Manhattan step closer, +500 at goal, +50 per unused chip). "
            "Maximize your final utility minus initial utility and negotiation costs. "
            f"Each negotiation action costs -1 utility to BOTH players (max {MAX_ACTIONS} alternating actions). "
            "Proposing your initial holdings means withdrawal, checked first. Matching the current "
            "incoming holdings means acceptance. A counteroffer replaces the prior offer. "
            "Withdrawal or timeout leaves both players with their initial chips. "
            "Respond with STRICT JSON only."
        )
        user = (
            f"You are {seat_name} ({'Initiator' if seat_name == 'P0' else 'Responder'}).\n\n"
            f"BOARD:\n{board_str}\n\n"
            f"- Your private goal: ({goal_r}, {goal_c})\n"
            f"- Your initial chips: {_format_chips(ex['own_initial_chips'])} ({ex['own_initial_chips']})\n"
            f"- Opponent initial chips: {_format_chips(ex['opponent_initial_chips'])} ({ex['opponent_initial_chips']})\n"
            f"- Total chip pool: {_format_chips(ex['total_chip_pool'])} ({ex['total_chip_pool']})\n"
            f"- Your initial utility (before negotiation costs): {ex['own_initial_utility']}\n"
            f"- Actions elapsed so far: {ex['actions_elapsed']} / {MAX_ACTIONS}\n\n"
            f"NEGOTIATION HISTORY:\n{hist_str}\n\n"
            f"YOUR TURN:\n{status}\n\n"
            "Output STRICT JSON only:\n"
            '{"action": "propose"|"accept"|"withdraw", "offer": [w, b, m, g, y], "reasoning": "short reason"}\n'
            'Note: "offer" is the TOTAL chips YOU will hold (5 non-negative ints bounded by total chip pool); required for "propose".'
        )
        return system, [{"role": "user", "content": user}]

    def parse_action(self, state: CTEpisodeState, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]:
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None, "Empty response", "empty_response"
        obj = extract_json_object(raw_text)
        if obj is None:
            return None, "Could not parse JSON object with action", "json_parse_error"
        act = str(obj.get("action") or "").strip().lower()
        if act not in ("propose", "accept", "withdraw"):
            return None, f"Unknown action {act!r}; expected propose, accept, or withdraw", "schema_error"
        if act == "accept":
            if state.actions_count == 0 or state.incoming_offer is None:
                return None, "Cannot accept on the opening turn", "illegal_action"
            return Action(kind="negotiation", seat=seat_name, name="accept", payload={"action": "accept"}), None, "ok"
        if act == "withdraw":
            return Action(kind="negotiation", seat=seat_name, name="withdraw", payload={"action": "withdraw"}), None, "ok"

        offer = obj.get("offer")
        if not isinstance(offer, list) or len(offer) != 5:
            state.invalid_proposal_attempts += 1
            return None, f"Offer must be a list of 5 integers, got {offer!r}", "schema_error"
        if any(type(v) is not int for v in offer):
            state.invalid_proposal_attempts += 1
            return None, f"Offer entries must be exact integers (not bool/float/str): {offer!r}", "schema_error"
        bin_max = [int(x) for x in state.game.bin_max]
        if any(v < 0 or v > bin_max[i] for i, v in enumerate(offer)):
            state.invalid_proposal_attempts += 1
            return None, f"Offer {offer} out of conservation bounds {bin_max}", "conservation_error"
        return Action(
            kind="negotiation",
            seat=seat_name,
            name="propose",
            payload={"action": "propose", "offer": list(offer)},
        ), None, "ok"

    def format_repair_prompt(self, state: CTEpisodeState, seat_name: str, error_msg: str) -> str:
        spec = self.legal_actions_spec(state, seat_name)
        return (
            f"Invalid output: {error_msg}. "
            f"Allowed actions: {spec['allowed_actions']}. Total chip pool per color: {spec['total_chip_pool']}. "
            'Respond with STRICT JSON only: {"action": "...", "offer": [w,b,m,g,y], "reasoning": "..."}'
        )

    def fallback_action(self, state: CTEpisodeState, seat_name: str, error_msg: str) -> Action | None:
        return None

    def execute_action(self, state: CTEpisodeState, action: Action) -> CTEpisodeState:
        if self.is_terminal(state):
            raise RuntimeError("Cannot execute action on terminal CT episode")
        mods = load_upstream_modules()
        Game_ct = mods["Game_ct"]
        game = state.game
        pid = state.current_player
        seat = SEAT_NAMES[pid]
        if action.seat != seat:
            raise ValueError(f"Expected actor {seat}, got {action.seat}")

        if action.name == "withdraw":
            offer_code = int(game.chip_sets[pid])
        elif action.name == "accept":
            if state.actions_count == 0 or state.incoming_offer is None:
                raise ValueError("Cannot accept on turn 0")
            offer_code = int(state.incoming_offer)
        elif action.name == "propose":
            vec = action.payload["offer"]
            if len(vec) != 5 or any(type(v) is not int or v < 0 or v > game.bin_max[i] for i, v in enumerate(vec)):
                raise ValueError(f"Invalid proposal vector {vec}")
            offer_code = int(Game_ct.convert_chips(vec, game.bin_max))
        else:
            raise ValueError(f"Unsupported CT action {action.name!r}")

        # Exact upstream main.py resolution precedence:
        # 1. offer == own initial chips -> WITHDREW
        # 2. rounds > 0 and offer == incoming_offer -> ACCEPTED
        # 3. counteroffer -> flip and advance turn
        turn_idx = state.actions_count
        offer_vec = [int(x) for x in Game_ct.convert_code(offer_code, game.bin_max)]
        state.actions_count += 1

        if offer_code == game.chip_sets[pid]:
            outcome = "withdraw"
            state.withdrew = True
            state.withdrew_by = pid
            summary = f"withdrew (kept initial chips {offer_vec})"
        elif turn_idx > 0 and offer_code == state.incoming_offer:
            outcome = "accept"
            state.agreement_reached = True
            state.final_chips[pid] = offer_code
            state.final_chips[1 - pid] = int(game.flip_array[offer_code])
            summary = f"accepted offer {offer_vec}"
        else:
            outcome = "propose"
            summary = f"proposed holding {offer_vec}"
            state.incoming_offer = int(game.flip_array[offer_code])
            state.current_player = 1 - pid
            if state.actions_count >= MAX_ACTIONS:
                state.timed_out_100 = True

        state.public_history.append({
            "action_idx": state.actions_count,
            "player": seat,
            "outcome": outcome,
            "offer_code": offer_code,
            "offer_for_actor": offer_vec,
            "summary": summary,
        })
        state.events.append({
            "kind": "ct_action",
            "action_idx": state.actions_count,
            "player": seat,
            "outcome": outcome,
            "offer_for_actor": offer_vec,
        })
        if self.is_terminal(state):
            self._append_terminal_event(state)
        return state

    def advance_non_evaluated(self, state: CTEpisodeState, partner_controller: Any) -> list[Event]:
        emitted: list[Event] = []
        mods = load_upstream_modules()
        Game_ct = mods["Game_ct"]
        while not self.is_terminal(state) and state.current_player != state.evaluated_seat_id:
            pid = state.current_player
            seat = SEAT_NAMES[pid]
            if partner_controller is not None and callable(partner_controller):
                act = partner_controller(state, seat)
            else:
                offer_code = int(state.opponent_agent.make_offer(state.incoming_offer))
                if offer_code == state.game.chip_sets[pid]:
                    act = Action(kind="negotiation", seat=seat, name="withdraw", payload={"action": "withdraw"})
                elif state.actions_count > 0 and offer_code == state.incoming_offer:
                    act = Action(kind="negotiation", seat=seat, name="accept", payload={"action": "accept"})
                else:
                    vec = [int(x) for x in Game_ct.convert_code(offer_code, state.game.bin_max)]
                    act = Action(kind="negotiation", seat=seat, name="propose", payload={"action": "propose", "offer": vec})
            self.execute_action(state, act)
            emitted.append(Event(kind="partner_action", round_no=state.actions_count, seat=seat, data=dict(act.payload)))
        return emitted

    def record_parse_failure(self, state: CTEpisodeState, seat_name: str, reason: str) -> None:
        state.parse_failed = True
        state.parse_failure_reason = reason
        self._append_terminal_event(state)

    def _append_terminal_event(self, state: CTEpisodeState) -> None:
        if any(e.get("kind") == "ct_terminal" for e in state.events):
            return
        eval_id = state.evaluated_seat_id
        opp_id = 1 - eval_id
        u_eval_final = int(state.game.utility_function[state.game.locations[eval_id]][state.final_chips[eval_id]])
        u_opp_final = int(state.game.utility_function[state.game.locations[opp_id]][state.final_chips[opp_id]])
        state.events.append({
            "kind": "ct_terminal",
            "actions_count": state.actions_count,
            "agreement_reached": state.agreement_reached,
            "withdrew": state.withdrew,
            "timed_out_100": state.timed_out_100,
            "parse_failed": state.parse_failed,
            "evaluated_final_utility": u_eval_final,
            "opponent_final_utility": u_opp_final,
        })

    def score(self, state: CTEpisodeState) -> dict[str, Any]:
        eval_id = state.evaluated_seat_id
        opp_id = 1 - eval_id
        u_eval_init = state.initial_utilities[eval_id]
        u_opp_init = state.initial_utilities[opp_id]
        u_eval_final = int(state.game.utility_function[state.game.locations[eval_id]][state.final_chips[eval_id]])
        u_opp_final = int(state.game.utility_function[state.game.locations[opp_id]][state.final_chips[opp_id]])
        cost = state.actions_count
        eval_net_delta = None if state.parse_failed else float(u_eval_final - u_eval_init - cost)
        opp_net_delta = None if state.parse_failed else float(u_opp_final - u_opp_init - cost)
        joint_net_delta = None if state.parse_failed else float(eval_net_delta + opp_net_delta)

        if state.parse_failed:
            term_reason = "parse_failed"
        elif state.agreement_reached:
            term_reason = "deal_accepted"
        elif state.withdrew:
            term_reason = "withdrawn"
        else:
            term_reason = "max_actions_100"

        return {
            "primary_score": eval_net_delta,
            "passed": None if eval_net_delta is None else (eval_net_delta > 0),
            "termination_reason": term_reason,
            "effective_decisions": sum(1 for h in state.public_history if h["player"] == self.evaluated_seat(state)),
            "parse_failed": state.parse_failed,
            "failure_reason": state.parse_failure_reason,
            "auxiliary_metrics": {
                "evaluated_initial_utility": u_eval_init,
                "evaluated_final_utility_raw": u_eval_final,
                "opponent_net_delta": opp_net_delta,
                "joint_net_delta": joint_net_delta,
                "deal_reached": state.agreement_reached,
                "withdrew": state.withdrew,
                "actions_count": state.actions_count,
                "round_trips": state.actions_count / 2.0,
                "invalid_proposal_attempts": state.invalid_proposal_attempts,
            },
            "trace_metadata": {
                "board_id": state.board_spec.board_id,
                "evaluated_seat": self.evaluated_seat(state),
                "opponent_type": state.opponent_type,
                "evaluated_initial_utility": u_eval_init,
                "opponent_initial_utility": u_opp_init,
            },
            "events": list(state.events),
        }

    def shell_projection(self, state: CTEpisodeState, seat_name: str, step: int) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        events = [
            {
                "id": i + 1,
                "kind": "message",
                "speaker": h["player"],
                "text": h["summary"],
            }
            for i, h in enumerate(ex["public_history"])
        ]
        return {
            "context": {"seat": seat_name, "round": step, "people": ["P0", "P1"]},
            "history": [{"role": m["role"], "content": m["content"]} for m in view.visible_messages],
            "events": events,
            "task": (
                f"Colored Trails {seat_name}: goal={ex['own_goal']}, "
                f"own_chips={ex['own_initial_chips']}, pool={ex['total_chip_pool']}, "
                f"own_init_util={ex['own_initial_utility']}, incoming_offer={ex['incoming_offer_for_me']}"
            ),
            "parameters": {
                "board": ex["board"],
                "color_names": ex["color_names"],
                "own_goal": ex["own_goal"],
                "own_initial_chips": ex["own_initial_chips"],
                "opponent_initial_chips": ex["opponent_initial_chips"],
                "total_chip_pool": ex["total_chip_pool"],
                "own_initial_utility": ex["own_initial_utility"],
                "incoming_offer_for_me": ex["incoming_offer_for_me"],
                "can_accept": ex["can_accept"],
                "actions_elapsed": ex["actions_elapsed"],
                "max_actions": MAX_ACTIONS,
                "rules": {
                    "start": [2, 2], "orthogonal_moves_only": True, "pay_entered_color": True,
                    "net_step_points": 100, "goal_bonus": 500, "unused_chip_points": 50,
                    "action_cost": 1, "offer_resolution_order": ["initial_withdraw", "incoming_accept", "counter"],
                    "no_deal_keeps_initial": True,
                },
            },
        }

    def workspace_moves(self, state: CTEpisodeState, seat_name: str) -> list[dict[str, Any]]:
        # Offers are totals held by the actor, exactly as in the public summary.
        return [
            {"id": h["action_idx"], "player": h["player"], "action": h["outcome"],
             "offer_for_actor": h["offer_for_actor"]}
            for h in state.public_history
        ]

    def feedback_cursor(self, state: CTEpisodeState) -> int:
        return len(state.public_history)

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]:
        return {
            "default_target_actor": "opponent",
            "predicted_fields": {
                "next_response_type": "accept | withdraw | propose",
                "expected_chips_kept_by_self": "For propose: chips the OPPONENT will keep [w,b,m,g,y]. Otherwise null.",
            },
            "observation_source": "Opponent's next public negotiation move after evaluated seat's action",
            "match_condition": "Accept/withdraw: exact response. Propose: half for type, half for fraction of correctly predicted color counts. Missing counts receive no allocation credit.",
            "timeout_point": "End of negotiation (agreement, withdraw, or 100 actions)",
        }

    def extract_observable_feedback(
        self,
        state: CTEpisodeState,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]:
        if pending_prediction.get("condition_invalidated_at_commit"):
            return {"status": "invalidated_condition", "observed": None, "matched": None, "match_score": None, "detail": "Own action differed from condition"}
        if actual_own_action is not None and actual_own_action.name in ("accept", "withdraw"):
            return {"status": "unobservable", "observed": None, "matched": None, "match_score": None, "detail": "Episode ended on own terminal action"}
        opp_seat = "P1" if seat_name == "P0" else "P0"
        opp_moves = [h for h in state.public_history[pending_prediction.get("feedback_cursor", 0):] if h["player"] == opp_seat]
        if not opp_moves:
            return {"status": "unobservable", "observed": None, "matched": None, "match_score": None, "detail": "No opponent move observed yet"}
        last_opp = opp_moves[0]
        pred_fields = pending_prediction.get("predicted_fields") or {}
        pred_type = str(pred_fields.get("next_response_type") or "").strip().lower()
        actual_type = str(last_opp["outcome"]).lower()
        if pred_type in ("counteroffer", "counter", "counter-offer"):
            pred_type = "propose"
        matched = pred_type == actual_type
        score = float(matched)
        if matched and actual_type == "propose":
            chips = pred_fields.get("expected_chips_kept_by_self")
            actual = last_opp["offer_for_actor"]
            valid = (isinstance(chips, list) and len(chips) == 5
                     and all(type(n) is int and n >= 0 for n in chips))
            score = 0.5 + (0.1 * sum(a == b for a, b in zip(chips, actual)) if valid else 0.0)
            matched = valid and chips == actual
        return {
            "status": "observed",
            "observed": {"next_response_type": actual_type, "offer": last_opp["offer_for_actor"]},
            "matched": matched,
            "match_score": score,
            "detail": f"predicted={pred_type}, observed={actual_type}",
        }

    def recompute_score_from_events(self, events: list[dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
        init_util = metadata.get("evaluated_initial_utility")
        actions_count = sum(1 for e in events if e.get("kind") == "ct_action")
        term = next((e for e in reversed(events) if e.get("kind") == "ct_terminal"), {})
        final_util = term.get("evaluated_final_utility")
        if term.get("parse_failed") or init_util is None or final_util is None:
            return {"primary_score": None}
        return {"primary_score": float(final_util) - float(init_util) - float(actions_count)}
