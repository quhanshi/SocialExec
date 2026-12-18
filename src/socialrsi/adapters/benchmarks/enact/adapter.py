"""EnactToM SocialTomAdapter with strict seat isolation and WSL Level 2/3 Habitat guard."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.adapters.benchmarks.enact.bridge import EnactRuntimeMissingError, EnactWslSession
from socialrsi.adapters.benchmarks.enact.catalog import (
    EnactTaskRecord,
    build_seat_visible_context,
    load_standard_catalog,
)
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.core.models import Action, Event, SeatView

PROTOCOL_VERSION = "enact_standard_2agent_v1"
MAX_STEPS = 20


@dataclass
class EnactState:
    record: EnactTaskRecord
    seed: int
    evaluated_seat_id: str
    diagnostic_baseline: bool = False
    level1_catalog_only: bool = False
    session: EnactWslSession | None = None
    step_no: int = 1
    turn_idx: int = 0
    done: bool = False
    functional_goal_satisfied: bool = False
    tom_probe_correct: bool = False
    observations_by_seat: dict[str, list[str]] = field(default_factory=dict)
    messages_received_by_seat: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)


class EnactToMAdapter:
    """EnactToM Standard adapter: Level 1 catalog/visibility on Windows, Level 2/3 strictly via WSL."""

    name = "enact"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION

    def initialize(self, scenario_ref: Any, *, seed: int = 0) -> EnactState:
        catalog = {rec.task_id: rec for rec in load_standard_catalog(two_agent_only=False)}
        diagnostic_baseline = False
        level1_catalog_only = False
        eval_seat_override: str | None = None

        if isinstance(scenario_ref, dict):
            task_id = str(scenario_ref.get("item_id") or scenario_ref.get("task_id") or "")
            diagnostic_baseline = bool(scenario_ref.get("diagnostic_baseline", False))
            level1_catalog_only = bool(scenario_ref.get("level1_catalog_only", False))
            if scenario_ref.get("evaluated_seat"):
                eval_seat_override = str(scenario_ref["evaluated_seat"])
            arm = str(scenario_ref.get("arm") or "")
            if diagnostic_baseline and arm == "text_base":
                raise ValueError("Baseline oracle diagnostic mode is disallowed for baseline arm 'text_base' (A).")
        elif isinstance(scenario_ref, EnactTaskRecord):
            task_id = scenario_ref.task_id
            catalog[task_id] = scenario_ref
        else:
            task_id = str(scenario_ref)

        if task_id not in catalog:
            raise KeyError(f"Unknown EnactToM task_id {task_id!r}")
        rec = catalog[task_id]
        eval_seat = eval_seat_override or rec.evaluated_seat
        if eval_seat not in rec.agent_ids:
            raise ValueError(f"Evaluated seat {eval_seat!r} not in task agents {rec.agent_ids}")

        session: EnactWslSession | None = None
        if not level1_catalog_only:
            session = EnactWslSession()
            session.start()
            session.reset_task(task_row=rec.raw, seed=seed)

        obs_map = {aid: [f"Initial spawn in scene {rec.scene_id} (step 0)."] for aid in rec.agent_ids}
        msg_map = {aid: [] for aid in rec.agent_ids}
        return EnactState(
            record=rec,
            seed=int(seed),
            evaluated_seat_id=eval_seat,
            diagnostic_baseline=diagnostic_baseline,
            level1_catalog_only=level1_catalog_only,
            session=session,
            observations_by_seat=obs_map,
            messages_received_by_seat=msg_map,
        )

    def close_state(self, state: EnactState) -> None:
        if state.session is not None:
            state.session.close()

    def evaluated_seat(self, state: EnactState) -> str:
        return state.evaluated_seat_id

    def current_actor(self, state: EnactState) -> str | None:
        if state.done or state.step_no > MAX_STEPS:
            return None
        agents = state.record.agent_ids
        return agents[state.turn_idx % len(agents)]

    def is_terminal(self, state: EnactState) -> bool:
        return state.done or state.step_no > MAX_STEPS

    def seat_view(self, state: EnactState, seat_name: str) -> SeatView:
        ctx = build_seat_visible_context(
            state.record,
            seat_name,
            diagnostic_baseline=state.diagnostic_baseline,
        )
        ctx["step_no"] = state.step_no
        ctx["observations"] = list(state.observations_by_seat.get(seat_name, []))
        ctx["messages_received"] = list(state.messages_received_by_seat.get(seat_name, []))
        return SeatView(
            seat_name=seat_name,
            round_no=state.step_no,
            max_rounds=MAX_STEPS,
            visible_messages=tuple(ctx["messages_received"]),
            submit_available=True,
            extra_visible=ctx,
        )

    def legal_actions_spec(self, state: EnactState, seat_name: str) -> dict[str, Any]:
        ctx = build_seat_visible_context(state.record, seat_name)
        return {
            "seat": seat_name,
            "allowed_primitives": ctx["own_allowed_actions"],
            "message_targets": ctx["own_message_targets"],
            "message_limit": ctx["own_message_limit"],
            "output_schema": {"action": "<PrimitiveName>[<arg>] | Wait[] | Communicate[<target>, <message>]"},
        }

    def render_turn_prompt(self, state: EnactState, seat_name: str) -> tuple[str, list[dict[str, str]]]:
        view = self.seat_view(state, seat_name)
        ctx = view.extra_visible
        sys_prompt = (
            "You are an embodied multi-agent collaborator in EnactToM Standard. "
            "You ONLY observe your own observations, secrets, and messages sent to you. "
            "Output ONLY JSON matching {\"action\": \"<Primitive>[<arg>]\"}."
        )
        user_msg = (
            f"TASK TITLE: {ctx['title']} (category={ctx['category']})\n"
            f"SHARED INSTRUCTION: {ctx['task_instruction']}\n"
            f"YOUR AGENT ID: {seat_name}\n"
            f"ALL AGENTS: {ctx['all_agents']}\n"
            f"YOUR ROLE: {ctx['own_role_description'] or seat_name}\n"
            f"YOUR SECRETS: {json.dumps(ctx['own_secrets'], ensure_ascii=False)}\n"
            f"YOUR ROOM RESTRICTIONS: {json.dumps(ctx['own_room_restrictions'], ensure_ascii=False)}\n"
            f"YOUR ALLOWED ACTIONS: {ctx['own_allowed_actions']}\n"
            f"YOUR MESSAGE TARGETS: {ctx['own_message_targets']} (limit={ctx['own_message_limit']})\n"
            f"RECENT OBSERVATIONS: {json.dumps(ctx['observations'][-4:], ensure_ascii=False)}\n"
            f"MESSAGES RECEIVED: {json.dumps(ctx['messages_received'][-4:], ensure_ascii=False)}\n"
        )
        return sys_prompt, [{"role": "user", "content": user_msg}]

    def parse_action(self, state: EnactState, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]:
        if not raw_text or not raw_text.strip():
            return None, "Empty response; return JSON {\"action\": \"Wait[]\"}", "empty_response"
        obj = extract_json_object(raw_text)
        if obj is None:
            return None, "Could not parse JSON EnactToM action", "json_parse_error"
        act_str = str(obj.get("action") or "").strip()
        if not act_str:
            return None, "Missing non-empty string field 'action'", "schema_error"
        prim = act_str.split("[", 1)[0].strip()
        allowed = set(self.legal_actions_spec(state, seat_name)["allowed_primitives"])
        if prim not in allowed:
            return None, f"Primitive {prim!r} is not in your allowed actions {sorted(allowed)}", "illegal_action"
        return Action(kind="enact_action", seat=seat_name, name=prim, payload={"action_str": act_str}, round_no=state.step_no), None, "ok"

    def format_repair_prompt(self, state: EnactState, seat_name: str, error_msg: str) -> str:
        allowed = self.legal_actions_spec(state, seat_name)["allowed_primitives"]
        return (
            f"Your previous action was rejected: {error_msg}\n"
            f"Return JSON {{\"action\": \"<Primitive>[<arg>]\"}} using one of {allowed}."
        )

    def fallback_action(self, state: EnactState, seat_name: str, error_msg: str) -> Action:
        return Action(
            kind="enact_action",
            seat=seat_name,
            name="Wait",
            payload={"action_str": "Wait[]", "fallback_reason": error_msg},
            round_no=state.step_no,
        )

    def _require_live_session(self, state: EnactState) -> EnactWslSession:
        if state.session is None:
            from socialrsi.adapters.benchmarks.enact.probe import probe_enact_environment

            raise EnactRuntimeMissingError(probe_enact_environment())
        return state.session

    def execute_action(self, state: EnactState, action: Action) -> list[Event]:
        self._require_live_session(state)
        raise NotImplementedError("Live Habitat stepping delegates through EnactWslSession once assets are installed.")

    def advance_non_evaluated(self, state: EnactState, partner_controller: Any) -> list[Event]:
        self._require_live_session(state)
        raise NotImplementedError("Live Habitat partner stepping requires EnactWslSession.")

    def shell_projection(self, state: EnactState, seat_name: str, step: int) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        return {
            "context": {
                "seat": seat_name,
                "round": step,
                "people": list(ex.get("all_agents") or []),
            },
            "history": [
                {
                    "role": m["role"] if m.get("role") in ("user", "assistant") else "user",
                    "content": str(m["content"] if "content" in m else m.get("text", m)),
                }
                for m in view.visible_messages
            ],
            "events": [
                {"id": i + 1, "kind": "observation", "speaker": "env", "text": str(obs)}
                for i, obs in enumerate(ex.get("observations") or [])
            ],
            "task": f"EnactToM Standard ({ex.get('category')}): {ex.get('task_instruction')}",
            "parameters": ex,
        }

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]:
        return {
            "default_target_actor": "partner",
            "predicted_fields": {
                "partner_next_action": "<Primitive>[<arg>] | Wait[] | Communicate[...]",
                "partner_location_belief": "string",
            },
            "observation_source": "Visible messages or physical state changes within evaluated seat's room",
            "match_condition": "Exact match when observable; otherwise unobservable",
            "timeout_point": f"Task goal completion or {MAX_STEPS} steps",
        }

    def extract_observable_feedback(
        self,
        state: EnactState,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]:
        if pending_prediction.get("condition_invalidated_at_commit"):
            return {"status": "invalidated_condition", "observed": None, "matched": None, "match_score": None, "detail": "Own action differed from condition"}
        msgs = state.messages_received_by_seat.get(seat_name, [])
        if not msgs:
            return {
                "status": "unobservable",
                "observed": None,
                "matched": None,
                "match_score": None,
                "detail": "Partner room/state outside direct sightline is unobservable.",
            }
        latest = msgs[-1]
        pred_act = str((pending_prediction.get("predicted_fields") or {}).get("partner_next_action") or "").strip().lower()
        obs_text = str(latest.get("text") or "").strip().lower()
        matched = bool(pred_act and pred_act in obs_text)
        return {
            "status": "observed",
            "observed": latest,
            "matched": matched,
            "match_score": 1.0 if matched else 0.0,
            "detail": f"latest_message={latest}",
        }

    def score(self, state: EnactState) -> dict[str, Any]:
        fg = 1.0 if state.functional_goal_satisfied else 0.0
        tp = 1.0 if state.tom_probe_correct else 0.0
        return {
            "primary_score": fg,
            "passed": bool(state.functional_goal_satisfied),
            "termination_reason": "functional_goal_satisfied" if state.functional_goal_satisfied else "step_limit",
            "effective_decisions": max(0, state.step_no - 1),
            "parse_failed": False,
            "failure_reason": "",
            "auxiliary_metrics": {
                "functional_goal_rate": fg,
                "tom_probe_accuracy": tp,
                "steps_taken": max(0, state.step_no - 1),
            },
            "events": list(state.events),
            "trace_metadata": {
                "task_id": state.record.task_id,
                "category": state.record.category,
                "scene_id": state.record.scene_id,
                "evaluated_seat": state.evaluated_seat_id,
            },
        }

    def recompute_score_from_events(self, events: list[dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
        fg = None
        tp = None
        for ev in reversed(events):
            if ev.get("kind") in ("enact_terminal", "terminal_eval"):
                raw_fg = ev.get("functional_success") if "functional_success" in ev else ev.get("functional_goal_satisfied")
                fg = 1.0 if raw_fg else 0.0
                tp = 1.0 if ev.get("tom_probe_correct") else 0.0
                break
        return {
            "primary_score": fg,
            "functional_goal_rate": fg,
            "tom_probe_accuracy": tp,
        }


__all__ = [
    "EnactState",
    "EnactToMAdapter",
    "MAX_STEPS",
    "PROTOCOL_VERSION",
]
