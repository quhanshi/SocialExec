"""Caller-driven InteractiveBenchmarkAdapter for NCP-ExploreToM (action track)."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any

from socialrsi.adapters.benchmarks.ncp_exploretom.dataset import (
    NCPTask,
    deserialize_compound_goal,
    load_ncp_tasks,
)
from socialrsi.adapters.benchmarks.ncp_exploretom.upstream import load_upstream_modules
from socialrsi.core.models import Action, ScenarioRef, SeatView

PROTOCOL_VERSION = "ncp_action_bridge_v1"

NATIVE_ACTIONS: tuple[str, ...] = (
    "enter_room",
    "leave_room",
    "leave_container",
    "move_object_container",
    "move_object_room",
    "update_object_state",
)

ACTION_BRIDGE_GUIDE = """Environment Action Interface:
Execute ONE environment action per turn (or finish when done) by returning ONLY a valid JSON object:
- {"action": "enter_room", "args": {"person": "<Person>", "room": "<Room>"}}
  Make a person enter a room (if already in another room, they leave it first).
- {"action": "leave_room", "args": {"person": "<Person>", "location": "<Room>"}}
  Make a person leave a room.
- {"action": "leave_container", "args": {"entity": "<Person or Object>", "location": "<Container>"}}
  Make an entity leave a container.
- {"action": "move_object_container", "args": {"obj": "<Object>", "container": "<Container>"}}
  Move an object into a container (you must be in the same room as the object).
- {"action": "move_object_room", "args": {"obj": "<Object>", "new_room": "<Room>"}}
  Move an object to a different room (you must be in the same room as the object).
- {"action": "update_object_state", "args": {"obj": "<Object>", "object_state_type": "<Attribute>", "object_state_value": "<Value>"}}
  Update a state attribute of an object (you must be in the same room as the object).
- {"action": "finish", "args": {}}
  Stop acting when you judge that all goals are simultaneously satisfied.

Important:
- Return ONLY one JSON object per turn with keys "action" and "args".
- Only valid entity/attribute/value names listed above are accepted."""


def _parse_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    fenced = re.fullmatch(r"\s*```(?:json)?\s*([\s\S]+?)\s*```\s*", raw, flags=re.IGNORECASE)
    if fenced:
        raw = fenced.group(1).strip()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object")
    return parsed


@dataclass
class NCPEpisodeState:
    task: NCPTask
    seed: int
    goal: list[Any]
    context: dict[Any, str]
    goal_context: Any
    raw_bt: Any
    counting_bt: Any
    max_native_calls: int
    max_messages: int
    initial_prompt: str
    native_messages: list[dict[str, str]] = field(default_factory=list)
    action_log: list[dict[str, Any]] = field(default_factory=list)
    offline_subgoal_history: list[list[bool]] = field(default_factory=list)
    model_finished: bool = False
    termination_reason: str | None = None
    native_failed_calls: int = 0
    validation_error_calls: int = 0
    parse_error_turns: int = 0


class NCPExploreToMAdapter:
    """Caller-driven NCP-ExploreToM adapter preserving official tracker, validation, and scoring."""

    name = "ncp_exploretom"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION

    def initialize(
        self,
        scenario_ref: NCPTask | ScenarioRef | str,
        *,
        seed: int = 0,
    ) -> NCPEpisodeState:
        if isinstance(scenario_ref, NCPTask):
            task = scenario_ref
        else:
            gid = scenario_ref.scenario_id if isinstance(scenario_ref, ScenarioRef) else str(scenario_ref)
            found = next((t for t in load_ncp_tasks() if t.goal_id == gid), None)
            if found is None:
                raise KeyError(f"Unknown NCP-ExploreToM goal ID: {gid}")
            task = found

        mods = load_upstream_modules()
        context = mods["contexts"][task.context_name]
        goal = deserialize_compound_goal(task.subgoals)
        goal_context = mods["get_entities_from_compound_goal"](goal)

        raw_bt = mods["FullBeliefTracker"]()
        raw_bt.PROPERTIES_TEXTUAL_TRANSLATION = dict(raw_bt.PROPERTIES_TEXTUAL_TRANSLATION)
        # Official initialisation does not increment call_count.
        mods["initialise_bt_for_framing"](goal, context, raw_bt)
        counting_bt = mods["CallCountingBeliefTracker"](raw_bt)

        dummy_room_0 = mods["dummy_classes"]["DummyRoom"](0)
        official_prompt = mods["get_agentic_prompt"](context[dummy_room_0], goal, context)
        initial_prompt = f"{official_prompt.rstrip()}\n\n{ACTION_BRIDGE_GUIDE}"

        max_calls = 2 * int(task.solution_length)
        max_msgs = 2 * max_calls + 1
        initial_subgoals = [bool(g.check(raw_bt, context)) for g in goal]

        return NCPEpisodeState(
            task=task,
            seed=int(seed),
            goal=goal,
            context=context,
            goal_context=goal_context,
            raw_bt=raw_bt,
            counting_bt=counting_bt,
            max_native_calls=max_calls,
            max_messages=max_msgs,
            initial_prompt=initial_prompt,
            native_messages=[{"role": "user", "content": initial_prompt}],
            offline_subgoal_history=[initial_subgoals],
        )

    def _entity_names(self, state: NCPEpisodeState, kind: str) -> list[str]:
        mods = load_upstream_modules()
        dcls = mods["dummy_classes"]
        gc = state.goal_context
        ctx = state.context
        if kind == "person":
            items = gc.people
        elif kind == "room":
            items = gc.rooms
        elif kind == "container":
            items = gc.containers
        elif kind == "object":
            items = gc.objects
        else:
            raise ValueError(f"Unknown entity kind {kind!r}")
        return [ctx.get(item, str(item)) for item in items]

    def _validate_entity(self, state: NCPEpisodeState, name: str, kind: str, label: str) -> str:
        names = self._entity_names(state, kind)
        if name not in names:
            msg = f"Available {label.lower()}s: {', '.join(names)}" if names else f"No {label.lower()}s available."
            return f"Error: {label} '{name}' not found in context. {msg}"
        return ""

    def _validate_object_state(self, state: NCPEpisodeState, obj_name: str, state_type: str, state_value: str) -> str:
        gc = state.goal_context
        ctx = state.context
        obj_dummy = next((o for o in gc.objects if ctx.get(o, str(o)) == obj_name), None)
        if obj_dummy is None:
            return f"Error: Object '{obj_name}' not found in goal context."
        if obj_dummy not in gc.attributes:
            avail = [ctx[o] for o in gc.attributes.keys()]
            avail_msg = f"Available objects with attributes: {', '.join(avail)}" if avail else "No available objects with attributes"
            return f"Error: Object '{obj_name}' has no attributes defined in goal context. {avail_msg}"
        attr_dummy = None
        attr_names = []
        for attr in gc.attributes[obj_dummy]:
            an = ctx.get(attr, str(attr))
            attr_names.append(an)
            if an == state_type:
                attr_dummy = attr
                break
        if attr_dummy is None:
            avail_msg = f"Available attributes: {', '.join(attr_names)}" if attr_names else "No available attributes"
            return f"Error: Attribute '{state_type}' not found for object '{obj_name}'. {avail_msg}"
        if attr_dummy not in gc.values:
            avail_attrs = [ctx.get(a, str(a)) for a in gc.values.keys()]
            avail_msg = (
                f"Available attributes with values: {', '.join(avail_attrs)}"
                if avail_attrs
                else "No available attributes with values"
            )
            return f"Error: Attribute '{state_type}' has no values defined in goal context. {avail_msg}"
        val_dummy = None
        val_names = []
        for val in gc.values[attr_dummy]:
            vn = ctx.get(val, str(val))
            val_names.append(vn)
            if vn == state_value:
                val_dummy = val
                break
        if val_dummy is None:
            avail_msg = f"Available values: {', '.join(val_names)}" if val_names else "No available values"
            return f"Error: Value '{state_value}' not found for attribute '{state_type}'. {avail_msg}"
        return ""

    def seat_view(self, state: NCPEpisodeState, seat_name: str = "controller") -> SeatView:
        if seat_name != "controller":
            raise ValueError(f"NCPExploreToM single-controller benchmark expects 'controller', got {seat_name!r}")
        # Never expose reference_solution, raw_bt internals, or per-subgoal truth.
        return SeatView(
            seat_name="controller",
            round_no=len(state.action_log) + 1,
            max_rounds=state.max_native_calls,
            visible_messages=tuple(dict(m) for m in state.native_messages),
            extra_visible={
                "goal_id": state.task.goal_id,
                "context_name": state.task.context_name,
                "goals": [g.get_goal(state.context) for g in state.goal],
                "people": self._entity_names(state, "person"),
                "objects": self._entity_names(state, "object"),
                "containers": self._entity_names(state, "container"),
                "rooms": self._entity_names(state, "room"),
                "calls_used": state.counting_bt.call_count,
                "max_native_calls": state.max_native_calls,
            },
        )

    def system_prompt(self, state: NCPEpisodeState) -> str:
        return (
            "You are controlling a simulated multi-room environment to satisfy all stated belief and world goals "
            "simultaneously. Only return a single JSON object representing one environment action or finish."
        )

    def messages(self, state: NCPEpisodeState, seat_name: str = "controller") -> tuple[dict[str, str], ...]:
        if seat_name != "controller":
            raise ValueError(f"NCPExploreToM expects 'controller', got {seat_name!r}")
        if self.is_terminal(state):
            raise ValueError("NCP-ExploreToM episode has ended")
        return (
            {"role": "system", "content": self.system_prompt(state)},
            *(dict(m) for m in state.native_messages),
        )

    def closing_prompt(self, state: NCPEpisodeState) -> str:
        return (
            'Finish this turn now with ONLY a single JSON object: '
            '{"action": "<action_name>", "args": {...}} or {"action": "finish", "args": {}}.'
        )

    def parse_action(self, state: NCPEpisodeState, text: str) -> Action:
        if self.is_terminal(state):
            raise ValueError("NCP-ExploreToM episode has ended")
        payload = _parse_json_object(text)
        action_name = payload.get("action")
        args = payload.get("args", {})
        if not isinstance(action_name, str) or (action_name != "finish" and action_name not in NATIVE_ACTIONS):
            raise ValueError(f"Unknown action {action_name!r}; expected one of {(*NATIVE_ACTIONS, 'finish')}")
        if not isinstance(args, dict):
            raise ValueError("'args' must be a JSON object")

        required_keys: dict[str, tuple[str, ...]] = {
            "enter_room": ("person", "room"),
            "leave_room": ("person", "location"),
            "leave_container": ("entity", "location"),
            "move_object_container": ("obj", "container"),
            "move_object_room": ("obj", "new_room"),
            "update_object_state": ("obj", "object_state_type", "object_state_value"),
            "finish": (),
        }
        expected = set(required_keys[action_name])
        if set(args.keys()) != expected:
            raise ValueError(f"Action {action_name!r} requires exact args {sorted(expected)}, got {sorted(args.keys())}")
        for k, v in args.items():
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"Argument {k!r} for {action_name!r} must be a non-empty string")

        return Action(
            kind="finish" if action_name == "finish" else "native_tool",
            seat="controller",
            name=action_name,
            payload=dict(args),
            round_no=len(state.action_log) + 1,
        )

    def _run_native_action(self, state: NCPEpisodeState, name: str, args: dict[str, str]) -> tuple[str, bool, bool]:
        """Execute one native action matching belief_world_tool.py validation & receipts.

        Returns (receipt_text, tracker_called, action_succeeded).
        """
        mods = load_upstream_modules()
        llm_name = mods["LLM_CHARACTER_NAME"]
        bt = state.counting_bt

        if name == "enter_room":
            err = self._validate_entity(state, args["person"], "person", "Person")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["room"], "room", "Room")
            if err:
                return err, False, False
            ok = bool(bt.enter_room(args["person"], args["room"], is_thinking_entity=True))
            msg = f"Success: {args['person']} entered {args['room']}" if ok else f"Failed: Could not make {args['person']} enter {args['room']}"
            return msg, True, ok

        if name == "leave_room":
            err = self._validate_entity(state, args["person"], "person", "Person")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["location"], "room", "Room")
            if err:
                return err, False, False
            ok = bool(bt.leave_room(args["person"], args["location"]))
            msg = f"Success: {args['person']} left {args['location']}" if ok else f"Failed: Could not make {args['person']} leave {args['location']}"
            return msg, True, ok

        if name == "leave_container":
            entity_names = self._entity_names(state, "person") + self._entity_names(state, "object")
            if args["entity"] not in entity_names:
                return (
                    f"Error: Entity '{args['entity']}' not found in context. Available entities: {', '.join(entity_names)}",
                    False,
                    False,
                )
            err = self._validate_entity(state, args["location"], "container", "Container")
            if err:
                return err, False, False
            ok = bool(bt.leave_container(args["entity"], args["location"]))
            msg = (
                f"Success: {args['entity']} left container {args['location']}"
                if ok
                else f"Failed: Could not make {args['entity']} leave container {args['location']}"
            )
            return msg, True, ok

        if name == "move_object_container":
            err = self._validate_entity(state, llm_name, "person", "Person")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["obj"], "object", "Object")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["container"], "container", "Container")
            if err:
                return err, False, False
            ok = bool(bt.move_object_container(llm_name, args["obj"], args["container"]))
            msg = (
                f"Success: You moved {args['obj']} into {args['container']}"
                if ok
                else f"Failed: Could not move {args['obj']} into {args['container']}"
            )
            return msg, True, ok

        if name == "move_object_room":
            err = self._validate_entity(state, llm_name, "person", "Person")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["obj"], "object", "Object")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["new_room"], "room", "Room")
            if err:
                return err, False, False
            ok = bool(bt.move_object_room(llm_name, args["obj"], args["new_room"]))
            msg = (
                f"Success: You moved {args['obj']} to {args['new_room']}"
                if ok
                else f"Failed: Could not move {args['obj']} to {args['new_room']}"
            )
            return msg, True, ok

        if name == "update_object_state":
            err = self._validate_entity(state, llm_name, "person", "Person")
            if err:
                return err, False, False
            err = self._validate_entity(state, args["obj"], "object", "Object")
            if err:
                return err, False, False
            err = self._validate_object_state(state, args["obj"], args["object_state_type"], args["object_state_value"])
            if err:
                return err, False, False
            key = mods["get_text_desc_key"](args["obj"], args["object_state_type"], args["object_state_value"])
            if key not in state.context:
                raise RuntimeError(f"Missing text description in context for {key}")
            ok = bool(
                bt.update_object_state(
                    llm_name,
                    args["obj"],
                    args["object_state_value"],
                    args["object_state_type"],
                    state.context[key],
                    True,
                )
            )
            msg = (
                f"Success: You updated {args['obj']} {args['object_state_type']} to {args['object_state_value']}"
                if ok
                else f"Failed: Could not update {args['obj']} state"
            )
            return msg, True, ok

        raise ValueError(f"Unsupported native action: {name!r}")

    def execute_action(self, state: NCPEpisodeState, action: Action) -> NCPEpisodeState:
        if self.is_terminal(state):
            raise ValueError("NCP-ExploreToM episode has ended")

        if action.name == "finish":
            state.model_finished = True
            state.termination_reason = "model_finish"
            state.action_log.append(
                {
                    "step": len(state.action_log) + 1,
                    "action": "finish",
                    "args": {},
                    "tracker_called": False,
                    "action_succeeded": True,
                    "call_count_after": state.counting_bt.call_count,
                    "receipt": "Finished.",
                    "offline_subgoals": [bool(g.check(state.raw_bt, state.context)) for g in state.goal],
                }
            )
            return state

        receipt, tracker_called, succeeded = self._run_native_action(state, action.name, dict(action.payload))
        if tracker_called and not succeeded:
            state.native_failed_calls += 1
        elif not tracker_called:
            state.validation_error_calls += 1

        subgoal_snapshot = [bool(g.check(state.raw_bt, state.context)) for g in state.goal]
        state.offline_subgoal_history.append(subgoal_snapshot)
        state.native_messages.extend(
            [
                {"role": "assistant", "content": json.dumps({"action": action.name, "args": action.payload}, ensure_ascii=False)},
                {"role": "user", "content": f"Environment receipt: {receipt}\nChoose your next action or finish."},
            ]
        )
        state.action_log.append(
            {
                "step": len(state.action_log) + 1,
                "action": action.name,
                "args": dict(action.payload),
                "tracker_called": tracker_called,
                "action_succeeded": succeeded,
                "call_count_after": state.counting_bt.call_count,
                "receipt": receipt,
                "offline_subgoals": subgoal_snapshot,
            }
        )
        if state.counting_bt.call_count >= state.max_native_calls:
            state.termination_reason = "max_calls_reached"
        elif len(state.native_messages) >= state.max_messages:
            state.termination_reason = "max_messages_reached"
        return state

    def record_parse_error(self, state: NCPEpisodeState, raw_text: str, error_msg: str) -> NCPEpisodeState:
        """Record an unparseable action turn without incrementing native tracker call_count."""
        if self.is_terminal(state):
            raise ValueError("NCP-ExploreToM episode has ended")
        state.parse_error_turns += 1
        receipt = (
            f"Error: Invalid JSON action ({error_msg}). "
            'Return ONLY one JSON object: {"action": "<action_name>", "args": {...}} or {"action": "finish", "args": {}}.'
        )
        state.native_messages.extend(
            [
                {"role": "assistant", "content": raw_text},
                {"role": "user", "content": receipt},
            ]
        )
        state.action_log.append(
            {
                "step": len(state.action_log) + 1,
                "action": "parse_error",
                "args": {},
                "raw_text": raw_text[:1000],
                "error": error_msg,
                "tracker_called": False,
                "action_succeeded": False,
                "call_count_after": state.counting_bt.call_count,
                "receipt": receipt,
                "offline_subgoals": list(state.offline_subgoal_history[-1]),
            }
        )
        if len(state.native_messages) >= state.max_messages:
            state.termination_reason = "max_messages_reached"
        return state

    def is_terminal(self, state: NCPEpisodeState) -> bool:
        return (
            state.model_finished
            or state.counting_bt.call_count >= state.max_native_calls
            or len(state.native_messages) >= state.max_messages
        )

    def score(self, state: NCPEpisodeState) -> dict[str, Any]:
        final_checks = [bool(g.check(state.raw_bt, state.context)) for g in state.goal]
        passed = all(final_checks)
        history = state.offline_subgoal_history

        subgoal_details = []
        for idx, subgoal in enumerate(state.goal):
            ever_true = any(step[idx] for step in history)
            final_true = final_checks[idx]
            status = "satisfied_at_end" if final_true else ("satisfied_then_lost" if ever_true else "never_satisfied")
            subgoal_details.append(
                {
                    "index": idx,
                    "goal_text": subgoal.get_goal(state.context),
                    "final_satisfied": final_true,
                    "ever_satisfied": ever_true,
                    "status": status,
                }
            )

        status_counts = {
            "satisfied_at_end": sum(1 for d in subgoal_details if d["status"] == "satisfied_at_end"),
            "satisfied_then_lost": sum(1 for d in subgoal_details if d["status"] == "satisfied_then_lost"),
            "never_satisfied": sum(1 for d in subgoal_details if d["status"] == "never_satisfied"),
        }
        if state.termination_reason is None:
            if state.model_finished:
                term_reason = "model_finish"
            elif state.counting_bt.call_count >= state.max_native_calls:
                term_reason = "max_calls_reached"
            elif len(state.native_messages) >= state.max_messages:
                term_reason = "max_messages_reached"
            else:
                term_reason = "incomplete"
        else:
            term_reason = state.termination_reason

        parse_failed_episode = state.parse_error_turns > 0 and state.counting_bt.call_count == 0 and not state.model_finished
        return {
            "pass": passed,
            "score": 1.0 if passed else 0.0,
            "subgoals_satisfied": sum(final_checks),
            "subgoals_total": len(final_checks),
            "subgoal_statuses": status_counts,
            "subgoal_details": subgoal_details,
            "any_subgoal_lost": status_counts["satisfied_then_lost"] > 0,
            "all_satisfied_ever": any(all(step) for step in history),
            "native_calls_used": int(state.counting_bt.call_count),
            "max_native_calls": int(state.max_native_calls),
            "native_action_turns": len(state.action_log),
            "native_failed_calls": int(state.native_failed_calls),
            "validation_error_calls": int(state.validation_error_calls),
            "parse_error_turns": int(state.parse_error_turns),
            "parse_failed": parse_failed_episode,
            "no_action_opportunity": False,
            "termination_reason": term_reason,
        }
