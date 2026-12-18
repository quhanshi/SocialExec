"""EnactToM SocialTomAdapter with strict seat isolation and WSL Level 2/3 Habitat guard."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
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
    pending: dict[str, Any] = field(default_factory=dict)
    decisions: dict[str, int] = field(default_factory=dict)
    done: bool = False
    functional_goal_satisfied: bool = False
    tom_probe_score: float | None = None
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

        state = EnactState(record=rec, seed=int(seed), evaluated_seat_id=eval_seat,
                           diagnostic_baseline=diagnostic_baseline, level1_catalog_only=level1_catalog_only,
                           observations_by_seat={a: [] for a in rec.agent_ids},
                           messages_received_by_seat={a: [] for a in rec.agent_ids})
        if not level1_catalog_only:
            if diagnostic_baseline:
                raise ValueError("Only standard private mode is supported in live games")
            session = state.session = EnactWslSession()
            try:
                session.start()
                self._receive(state, session.reset_task(task_row=rec.raw, seed=seed, max_steps=MAX_STEPS))
            except BaseException:
                session.close()
                raise
        return state

    def _receive(self, state, reply):
        state.pending = reply
        if reply["kind"] == "terminal":
            if type(reply["functional_success"]) is not bool:
                raise ValueError("Missing native functional_success")
            state.done = True
            state.functional_goal_satisfied = reply["functional_success"]
            state.tom_probe_score = reply.get("literal_tom_probe_score")
            state.events.append({"kind": "enact_terminal", "functional_success": state.functional_goal_satisfied,
                                 "literal_tom_probe_score": state.tom_probe_score, "turns": reply["turns"]})
            return
        actor = reply["seat"]
        if actor not in state.record.agent_ids or reply["kind"] not in {"decision", "perception", "probe"}:
            raise ValueError("Invalid EnactToM native request")
        if reply["kind"] == "decision":
            state.step_no = state.decisions.get(actor, 0) + 1
            if state.step_no > MAX_STEPS:
                raise RuntimeError("Native planner exceeded the decision budget")
            # The native text planner already includes the seat's visible history.
            state.observations_by_seat[actor] = [reply["prompt"]]
            for msg in reply.get("messages", []):
                state.messages_received_by_seat[actor].append(
                    {"role": "user", "content": f"Agent_{msg['from']} said: {msg['text']}"})

    def close_state(self, state: EnactState) -> None:
        if state.session is not None:
            state.session.close()

    def evaluated_seat(self, state: EnactState) -> str:
        return state.evaluated_seat_id

    def current_actor(self, state: EnactState) -> str | None:
        if state.done or not state.pending:
            return None
        return state.pending["seat"] if state.pending["kind"] == "decision" else "__auxiliary__"

    def is_terminal(self, state: EnactState) -> bool:
        return state.done

    def seat_view(self, state: EnactState, seat_name: str) -> SeatView:
        ctx = build_seat_visible_context(
            state.record,
            seat_name,
            diagnostic_baseline=state.diagnostic_baseline,
        )
        for private in ("scene_id", "task_id"):
            ctx.pop(private, None)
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
            "output_schema": {"action": "<PrimitiveName>[<arg>] | Wait[] | Communicate[<message>, <target>]"},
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
        if ctx["observations"]:
            user_msg = (f"Native seat context for {seat_name} (examples are context only):\n"
                        f"{ctx['observations'][-1]}\nReturn one action as JSON, no thought or assignment tags.")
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
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*\[[^\r\n]*\]", act_str):
            return None, "Expected one Primitive[arguments]", "schema_error"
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
        session = self._require_live_session(state)
        if self.current_actor(state) != action.seat or state.pending["kind"] != "decision":
            raise ValueError("Action for wrong EnactToM seat")
        text = action.payload["action_str"]
        seat = action.seat
        step = state.step_no
        state.decisions[seat] = step
        state.events.append({"kind": "enact_action", "seat": seat, "round": step, "action": text,
                             "observation": state.pending["prompt"], "fallback": action.payload.get("fallback_reason")})
        self._receive(state, session.step(seat=seat, kind="decision", response=text))
        return [Event(kind="enact_action", seat=seat, round_no=step, data={"action": text})]

    def advance_non_evaluated(self, state: EnactState, partner_controller: Any) -> list[Event]:
        session = self._require_live_session(state)
        req = state.pending
        if req["kind"] == "decision":
            if req["seat"] == state.evaluated_seat_id:
                raise ValueError("Cannot delegate evaluated seat")
            return self.execute_action(state, partner_controller.decide(self, state, req["seat"]))
        if req["kind"] not in ("perception", "probe"):
            raise ValueError("No pending EnactToM request")
        response = partner_controller.auxiliary(req)
        self._receive(state, session.step(seat=req["seat"], kind=req["kind"], response=response))
        return []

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
                {"id": i + 1, "kind": "message", "speaker": "env", "text": str(obs)}
                for i, obs in enumerate(ex.get("observations") or [])
            ],
            "task": f"EnactToM Standard ({ex.get('category')}): {ex.get('task_instruction')}",
            "parameters": {"seat_name": seat_name, "round_no": step},
        }

    def feedback_cursor(self, state):
        seat = state.evaluated_seat_id
        return len(state.messages_received_by_seat[seat])

    def h_prediction_schema(self, state=None):
        return {"default_target_actor": "partner", "predicted_fields": {"message_received": "true | false"},
                "observation_source": "Messages delivered to this seat before its next decision",
                "match_condition": "Exact match on new delivery. No next observation is unobservable.",
                "timeout_point": "Next decision or terminal"}

    def extract_observable_feedback(self, state, seat_name, pending_prediction, actual_own_action):
        status = ("invalidated_condition" if pending_prediction.get("condition_invalidated_at_commit")
                  else "unobservable" if state.done else "observed")
        if status != "observed":
            return {"status": status, "observed": None, "matched": None, "match_score": None}
        seen = len(state.messages_received_by_seat[seat_name]) > pending_prediction.get("feedback_cursor", 0)
        matched = (pending_prediction.get("predicted_fields") or {}).get("message_received") is seen
        return {"status": status, "observed": {"message_received": seen}, "matched": matched,
                "match_score": float(matched)}

    def score(self, state: EnactState) -> dict[str, Any]:
        fg = 1.0 if state.functional_goal_satisfied else 0.0
        if not state.done:
            raise RuntimeError("EnactToM requires a native terminal evaluation")
        tp = state.tom_probe_score
        return {
            "primary_score": fg,
            "passed": bool(state.functional_goal_satisfied),
            "termination_reason": "functional_goal_satisfied" if state.functional_goal_satisfied else "step_limit",
            "effective_decisions": state.decisions.get(state.evaluated_seat_id, 0),
            "parse_failed": False,
            "failure_reason": "",
            "auxiliary_metrics": {
                "functional_goal_rate": fg,
                "tom_probe_accuracy": tp,
                "steps_taken": state.events[-1]["turns"],
                "literal_tom_probe_score": tp,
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
                tp = ev.get("literal_tom_probe_score")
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
