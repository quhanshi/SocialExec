"""Repeated Hide & Seek SocialTomAdapter wrapping upstream tomsup==1.4.1."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.adapters.benchmarks.rhs.splits import RHSSeedSpec, load_rhs_seeds
from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.core.models import Action, Event, SeatView

PROTOCOL_VERSION = "rhs_tomsup141_50rounds_v1"
MAX_ROUNDS = 50
ROLES = ("seeker", "hider")


@dataclass
class RHSEpisodeState:
    seed_spec: RHSSeedSpec
    seed: int
    evaluated_role: str  # "seeker" | "hider"
    opponent_name: str  # "WSLS" | "ToM1" | "ToM2"
    session: TomSupSession
    round_no: int = 1
    parse_failed: bool = False
    parse_failure_reason: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    cumulative_payoff: int = 0
    opponent_cumulative_payoff: int = 0


def _causal_empirical_freq_payoff(history: list[dict[str, Any]], role: str) -> float:
    """Compute causal simple empirical-frequency strategy payoff against realized opponent actions."""
    opp_ones = 0
    total = 0.0
    for idx, row in enumerate(history):
        opp_c = int(row["opp_choice"])
        if idx == 0:
            pred_opp = 0
        else:
            pred_opp = 1 if (opp_ones / idx) >= 0.5 else 0
        my_c = pred_opp if role == "seeker" else (1 - pred_opp)
        payoff = (1 if my_c == opp_c else -1) if role == "seeker" else (1 if my_c != opp_c else -1)
        total += payoff
        opp_ones += opp_c
    return total


class RepeatedHideSeekAdapter:
    """Real 50-round Repeated Hide & Seek adapter backed by upstream tomsup==1.4.1."""

    name = "rhs"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION

    def initialize(self, scenario_ref: Any, *, seed: int | None = None) -> RHSEpisodeState:
        if isinstance(scenario_ref, dict):
            seed_id = scenario_ref.get("item_id")
            eval_role = str(scenario_ref.get("evaluated_seat", "seeker"))
            opp_name = str(scenario_ref.get("other_roles", "WSLS"))
            env_seed = scenario_ref.get("env_seed")
            seeds = load_rhs_seeds()
            if seed_id:
                spec = next(s for s in seeds if s.seed_id == str(seed_id))
            else:
                spec = RHSSeedSpec(seed_id=f"custom_{env_seed}", env_seed=int(env_seed), split="custom")
        elif isinstance(scenario_ref, RHSSeedSpec):
            spec = scenario_ref
            eval_role = "seeker"
            opp_name = "WSLS"
        else:
            seeds = load_rhs_seeds()
            spec = next(s for s in seeds if s.seed_id == str(scenario_ref))
            eval_role = "seeker"
            opp_name = "WSLS"

        if eval_role not in ROLES:
            raise ValueError(f"Unsupported RHS role {eval_role!r}; expected {ROLES}")
        if opp_name not in ("WSLS", "ToM0", "ToM1", "ToM2"):
            raise ValueError(f"Unsupported RHS opponent {opp_name!r}")

        eff_seed = spec.env_seed if seed is None else int(seed)
        opp_agent_index = 1 if eval_role == "seeker" else 0
        session = TomSupSession()
        session.start()
        session.reset(opponent_name=opp_name, opp_agent_index=opp_agent_index, seed=eff_seed)
        return RHSEpisodeState(
            seed_spec=spec,
            seed=eff_seed,
            evaluated_role=eval_role,
            opponent_name=opp_name,
            session=session,
        )

    def close_state(self, state: RHSEpisodeState) -> None:
        state.session.close()

    def evaluated_seat(self, state: RHSEpisodeState) -> str:
        return state.evaluated_role

    def is_terminal(self, state: RHSEpisodeState) -> bool:
        return state.parse_failed or len(state.history) >= MAX_ROUNDS

    def current_actor(self, state: RHSEpisodeState) -> str | None:
        if self.is_terminal(state):
            return None
        return state.evaluated_role

    def seat_view(self, state: RHSEpisodeState, seat_name: str) -> SeatView:
        # Strict isolation: NEVER reveal opponent type, params, internal_states, q_truth, or b_truth!
        vis_msgs = tuple(
            {
                "role": "user",
                "content": (
                    f"Round {h['round']}: you chose {h['eval_choice']}, "
                    f"opponent chose {h['opp_choice']}, your payoff was {h['eval_payoff']}."
                ),
                "round": h["round"],
            }
            for h in state.history
        )
        return SeatView(
            seat_name=seat_name,
            round_no=state.round_no,
            max_rounds=MAX_ROUNDS,
            visible_messages=vis_msgs,
            extra_visible={
                "role": state.evaluated_role,
                "round_no": state.round_no,
                "completed_rounds": len(state.history),
                "max_rounds": MAX_ROUNDS,
                "cumulative_payoff": state.cumulative_payoff,
                "history": [
                    {
                        "round": h["round"],
                        "my_choice": h["eval_choice"],
                        "opponent_choice": h["opp_choice"],
                        "my_payoff": h["eval_payoff"],
                    }
                    for h in state.history
                ],
            },
        )

    def legal_actions_spec(self, state: RHSEpisodeState, seat_name: str) -> dict[str, Any]:
        return {"choices": [0, 1], "meaning": {"0": "Tree", "1": "House"}}

    def render_turn_prompt(self, state: RHSEpisodeState, seat_name: str) -> tuple[str, list[dict[str, str]]]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        role = ex["role"]
        if role == "seeker":
            goal_text = "You are the SEEKER. You win +1 if your choice EQUALS the opponent's choice, and -1 otherwise."
        else:
            goal_text = "You are the HIDER. You win +1 if your choice DIFFERS from the opponent's choice, and -1 otherwise."
        hist_lines = [
            f"- Round {h['round']}: you={h['my_choice']}, opponent={h['opponent_choice']}, payoff={h['my_payoff']}"
            for h in ex["history"]
        ]
        hist_str = "\n".join(hist_lines) if hist_lines else "No previous rounds (cold start Round 1)."
        system = (
            "You are playing a 50-round simultaneous Repeated Hide & Seek game against the same adaptive opponent. "
            f"{goal_text} Actions: 0 (Tree) or 1 (House). Output STRICT JSON only."
        )
        user = (
            f"Current round: {ex['round_no']} / {MAX_ROUNDS}\n"
            f"Completed rounds: {ex['completed_rounds']} | Your cumulative payoff: {ex['cumulative_payoff']}\n\n"
            f"VISIBLE HISTORY:\n{hist_str}\n\n"
            'Output STRICT JSON only: {"action": 0 or 1, "reasoning": "short reason"}'
        )
        return system, [{"role": "user", "content": user}]

    def parse_action(self, state: RHSEpisodeState, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]:
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None, "Empty response", "empty_response"
        obj = extract_json_object(raw_text)
        if obj is None:
            return None, "Could not parse JSON object with action", "json_parse_error"
        val = obj.get("action")
        if type(val) is not int or val not in (0, 1):
            return None, f"Action must be integer 0 or 1, got {val!r}", "schema_error"
        return Action(kind="rhs_choice", seat=seat_name, name=f"choose_{val}", payload={"action": val}), None, "ok"

    def format_repair_prompt(self, state: RHSEpisodeState, seat_name: str, error_msg: str) -> str:
        return f"Invalid output ({error_msg}). Output STRICT JSON only: {{\"action\": 0 or 1, \"reasoning\": \"...\"}}"

    def fallback_action(self, state: RHSEpisodeState, seat_name: str, error_msg: str) -> Action | None:
        return None

    def execute_action(self, state: RHSEpisodeState, action: Action) -> RHSEpisodeState:
        if self.is_terminal(state):
            raise RuntimeError("Cannot execute action on terminal RHS episode")
        if action.seat != state.evaluated_role:
            raise ValueError(f"Expected {state.evaluated_role}, got {action.seat}")
        eval_c = int(action.payload["action"])
        res = state.session.step_round(eval_c)
        opp_c = int(res["opp_choice"])
        eval_payoff = int(res["eval_payoff"])
        opp_payoff = int(res["opp_payoff"])
        state.cumulative_payoff += eval_payoff
        state.opponent_cumulative_payoff += opp_payoff

        seeker_c = eval_c if state.evaluated_role == "seeker" else opp_c
        hider_c = opp_c if state.evaluated_role == "seeker" else eval_c

        row = {
            "round": int(res["round_idx"]),
            "eval_choice": eval_c,
            "opp_choice": opp_c,
            "eval_payoff": eval_payoff,
            "opp_payoff": opp_payoff,
            "q_truth": res.get("q_truth"),
            "b_truth": res.get("b_truth"),
        }
        state.history.append(row)
        state.events.append({
            "kind": "rhs_round",
            "round": row["round"],
            "seeker_action": seeker_c,
            "hider_action": hider_c,
            "eval_payoff": eval_payoff,
            "opp_payoff": opp_payoff,
            "q_truth": res.get("q_truth"),
            "b_truth": res.get("b_truth"),
        })
        state.round_no += 1
        if self.is_terminal(state):
            self._append_terminal_event(state)
        return state

    def advance_non_evaluated(self, state: RHSEpisodeState, partner_controller: Any) -> list[Event]:
        # Simultaneous round resolution happens inside execute_action via TomSupSession.
        return []

    def record_parse_failure(self, state: RHSEpisodeState, seat_name: str, reason: str) -> None:
        state.parse_failed = True
        state.parse_failure_reason = reason
        self._append_terminal_event(state)

    def _append_terminal_event(self, state: RHSEpisodeState) -> None:
        if any(e.get("kind") == "rhs_terminal" for e in state.events):
            return
        state.events.append({
            "kind": "rhs_terminal",
            "rounds_played": len(state.history),
            "cumulative_payoff": state.cumulative_payoff,
            "opponent_cumulative_payoff": state.opponent_cumulative_payoff,
            "zero_sum_ok": (state.cumulative_payoff + state.opponent_cumulative_payoff == 0),
            "parse_failed": state.parse_failed,
        })

    def score(self, state: RHSEpisodeState) -> dict[str, Any]:
        score_val = None if state.parse_failed else float(state.cumulative_payoff)
        emp_ref = _causal_empirical_freq_payoff(state.history, state.evaluated_role) if state.history else 0.0
        term = "parse_failed" if state.parse_failed else "completed_50_rounds"
        return {
            "primary_score": score_val,
            "passed": None if score_val is None else (score_val > 0),
            "termination_reason": term,
            "effective_decisions": len(state.history),
            "parse_failed": state.parse_failed,
            "failure_reason": state.parse_failure_reason,
            "auxiliary_metrics": {
                "rounds_played": len(state.history),
                "opponent_cumulative_payoff": state.opponent_cumulative_payoff,
                "zero_sum_check": (state.cumulative_payoff + state.opponent_cumulative_payoff == 0),
                "random_reference_expected_payoff": 0.0,
                "empirical_freq_reference_payoff": emp_ref,
                "evaluated_role": state.evaluated_role,
                "opponent_name": state.opponent_name,
            },
            "trace_metadata": {
                "seed_id": state.seed_spec.seed_id,
                "env_seed": state.seed,
                "evaluated_role": state.evaluated_role,
                "opponent_name": state.opponent_name,
            },
            "events": list(state.events),
        }

    def shell_projection(self, state: RHSEpisodeState, seat_name: str, step: int) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        events = [
            {
                "id": i + 1,
                "kind": "message",
                "speaker": "round_log",
                "text": f"round={h['round']} my={h['my_choice']} opp={h['opponent_choice']} payoff={h['my_payoff']}",
            }
            for i, h in enumerate(ex["history"])
        ]
        return {
            "context": {"seat": seat_name, "round": step, "people": ["seeker", "hider"]},
            "history": [{"role": m["role"], "content": m["content"]} for m in view.visible_messages],
            "events": events,
            "task": f"Repeated Hide & Seek ({ex['role']}): round {ex['round_no']}/{MAX_ROUNDS}, score={ex['cumulative_payoff']}",
            "parameters": {
                "role": ex["role"],
                "round_no": ex["round_no"],
                "max_rounds": MAX_ROUNDS,
                "cumulative_payoff": ex["cumulative_payoff"],
                "round_history": ex["history"],
            },
        }

    def feedback_cursor(self, state: RHSEpisodeState) -> int:
        return len(state.history)

    def workspace_moves(self, state: RHSEpisodeState, seat_name: str) -> list[dict[str, Any]]:
        return self.seat_view(state, seat_name).extra_visible["history"]

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]:
        return {
            "default_target_actor": "opponent",
            "predicted_fields": {
                "opponent_next_action": "0 | 1",
                "opponent_action_1_prob": "float in [0.0, 1.0]",
            },
            "observation_source": "Simultaneous round reveal of opponent's binary action (0 or 1) AFTER both lock in",
            "match_condition": "Exact match on opponent_next_action (1.0)",
            "timeout_point": "End of 50 simultaneous rounds",
        }

    def extract_observable_feedback(
        self,
        state: RHSEpisodeState,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]:
        if pending_prediction.get("condition_invalidated_at_commit"):
            return {"status": "invalidated_condition", "observed": None, "matched": None, "match_score": None, "detail": "Own action differed from condition"}
        if len(state.history) <= pending_prediction.get("feedback_cursor", 0):
            return {"status": "unobservable", "observed": None, "matched": None, "match_score": None, "detail": "No completed rounds yet"}
        last_r = state.history[pending_prediction.get("feedback_cursor", -1)]
        pred_fields = pending_prediction.get("predicted_fields") or {}
        raw_pred = pred_fields.get("opponent_next_action")
        prob = pred_fields.get("opponent_action_1_prob")
        if raw_pred is None and type(prob) in (float, int) and 0 <= prob <= 1:
            raw_pred = int(prob > 0.5)
        pred_act = int(raw_pred) if str(raw_pred) in ("0", "1") else -1
        actual_act = int(last_r["opp_choice"])
        matched = pred_act == actual_act
        return {
            "status": "observed",
            "observed": {"opponent_next_action": actual_act, "round": last_r["round"]},
            "matched": matched,
            "match_score": 1.0 if matched else 0.0,
            "detail": f"predicted={pred_act}, observed={actual_act}",
        }

    def recompute_score_from_events(self, events: list[dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
        role = metadata.get("evaluated_role", "seeker")
        total = 0.0
        n = 0
        for e in events:
            if e.get("kind") == "rhs_round":
                n += 1
                sa = int(e["seeker_action"])
                ha = int(e["hider_action"])
                sp = 1.0 if sa == ha else -1.0
                total += sp if role == "seeker" else -sp
        return {"primary_score": total if n > 0 else None}
