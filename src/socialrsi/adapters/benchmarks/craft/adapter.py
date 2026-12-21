"""CRAFT SocialTomAdapter wrapping upstream EnhancedGameState, oracle candidates & TaskProgressTracker."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import json
import random
import re
from typing import Any

from socialrsi.adapters.benchmarks.craft.splits import CraftStructureSpec, load_craft_structures
from socialrsi.adapters.benchmarks.craft.upstream import load_upstream_modules
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.core.models import Action, Event, SeatView

PROTOCOL_MAIN = "craft_all3_fixed_perm_v3"
PROTOCOL_UPSTREAM_RESAMPLE = "craft_upstream_resample_v3"
MAX_ROUNDS = 20
DIRECTORS = ("D1", "D2", "D3")

DIRECTOR_PERSPECTIVES = {
    "D1": "From left to right, you see cells (0,0), (1,0), (2,0) across all layers (left wall).",
    "D2": "From left to right, you see cells (0,0), (0,1), (0,2) across all layers (back wall).",
    "D3": "From left to right, you see cells (0,2), (1,2), (2,2) across all layers (right wall).",
}


@dataclass
class CraftEpisodeState:
    spec: CraftStructureSpec
    seed: int
    evaluated_seat_name: str  # "D1" | "D2" | "D3"
    protocol_version: str
    game_state: Any
    target_director_views: dict[str, Any]
    round_no: int = 1
    round_order: list[str] = field(default_factory=list)
    round_actor_idx: int = 0
    round_director_msgs: dict[str, str] = field(default_factory=dict)
    round_start_public_history: list[dict[str, Any]] = field(default_factory=list)
    public_history: list[dict[str, Any]] = field(default_factory=list)
    turn_records: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    parse_failed: bool = False
    parse_failure_reason: str = ""
    mute_directors: bool = False
    failed_moves: int = 0
    clarifications: int = 0
    removals: int = 0
    successful_moves: int = 0
    evaluated_spoke_turns: int = 0


def _compute_round_order(protocol_version: str, seed: int, round_no: int) -> list[str]:
    rng = random.Random(seed * 1009 + round_no)
    if protocol_version == PROTOCOL_UPSTREAM_RESAMPLE:
        order = rng.choices(list(DIRECTORS), k=3)
        rng.shuffle(order)
        return order
    order = list(DIRECTORS)
    rng.shuffle(order)
    return order


def _parse_builder_move_text(text: str) -> dict[str, Any]:
    s = (text or "").strip().strip("[]")
    if s.upper().startswith("CLARIFY:"):
        return {"action": "clarify", "clarification": s.split(":", 1)[1].strip()}
    if s.upper().startswith(("PLACE:", "REMOVE:")):
        # Split only once. A natural-language confirmation can contain colons.
        fields, reason = re.split(r":CONFIRM:", s, maxsplit=1, flags=re.IGNORECASE)
        parts = [p.strip() for p in fields.split(":")]
        kind = parts.pop(0).lower()
        block = parts.pop(0) if kind == "place" else None
        position, layer, *span = parts
        if len(span) == 2 and span[0].lower() == "span_to":
            span = span[1:]
        if len(span) > 1 or (span and span[0].lower() in ("", "span_to")):
            raise ValueError("Expected one span endpoint")
        move = {"action": kind, "position": position, "layer": int(layer),
                "span_to": span[0] if span else None, "confirmation": reason.strip()}
        if block is not None:
            move["block"] = block
        return move
    obj = extract_json_object(text)
    if obj and obj.get("action") == "clarify" and isinstance(obj.get("clarification"), str):
        return {"action": "clarify", "clarification": obj["clarification"]}
    if (obj and obj.get("action") in ("place", "remove") and isinstance(obj.get("position"), str)
            and type(obj.get("layer")) is int
            and (obj["action"] != "place" or isinstance(obj.get("block"), str))):
        return {key: obj[key] for key in ("action", "block", "position", "layer", "span_to") if key in obj}
    raise ValueError(f"Could not parse Builder move: {text[:180]!r}")


def _parse_director_message_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty Director response")
    m = re.search(r"<message>\s*(.*?)\s*</message>", text, re.DOTALL | re.IGNORECASE)
    if m and m.group(1).strip():
        return m.group(1).strip()
    obj = extract_json_object(text)
    if obj and isinstance(obj.get("message"), str) and obj["message"].strip():
        return obj["message"].strip()
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    if cleaned:
        return cleaned
    raise ValueError("No Director message extracted")


def _format_oracle_moves(moves: list[dict[str, Any]]) -> str:
    lines = []
    for m in moves:
        if m["action"] == "place":
            if m.get("span_to"):
                lines.append(f"  PLACE {m['block']} at {m['position']} layer {m['layer']} spanning to {m['span_to']}")
            else:
                lines.append(f"  PLACE {m['block']} at {m['position']} layer {m['layer']}")
        else:
            if m.get("span_to"):
                lines.append(f"  REMOVE from {m['position']} layer {m['layer']} spanning to {m['span_to']}")
            else:
                lines.append(f"  REMOVE from {m['position']} layer {m['layer']}")
    return "\n".join(lines)


class CraftAdapter:
    """Real CRAFT adapter preserving upstream physics, 5 oracle candidates, and progress scoring."""

    name = "craft"
    owns_episode_loop = False

    def __init__(self, protocol_version: str = PROTOCOL_MAIN) -> None:
        if protocol_version not in (PROTOCOL_MAIN, PROTOCOL_UPSTREAM_RESAMPLE):
            raise ValueError(f"Unsupported CRAFT protocol {protocol_version!r}")
        self.protocol_version = protocol_version

    def initialize(self, scenario_ref: Any, *, seed: int = 0) -> CraftEpisodeState:
        mods = load_upstream_modules()
        EnhancedGameState = mods["EnhancedGameState"]
        get_director_views = mods["get_director_views"]

        if isinstance(scenario_ref, dict):
            sid = scenario_ref.get("item_id")
            eval_seat = str(scenario_ref.get("evaluated_seat", "D1"))
            proto = str(scenario_ref.get("protocol_version") or self.protocol_version)
            items = load_craft_structures()
            spec = next(s for s in items if s.structure_id == str(sid))
        elif isinstance(scenario_ref, CraftStructureSpec):
            spec = scenario_ref
            eval_seat = "D1"
            proto = self.protocol_version
        else:
            items = load_craft_structures()
            spec = next(s for s in items if s.structure_id == str(scenario_ref))
            eval_seat = "D1"
            proto = self.protocol_version

        if eval_seat not in DIRECTORS:
            raise ValueError(f"Evaluated seat must be one of {DIRECTORS}, got {eval_seat!r}")

        target_structure = copy.deepcopy(spec.structure)
        target_spans = {int(k): [(str(a), str(b)) for a, b in v] for k, v in spec.spans.items()}
        # Empty starting structure as required by Section 5.3.
        gs = EnhancedGameState(
            target_structure=target_structure,
            target_spans=target_spans,
            strict_target=False,
            partComplete=False,
        )
        target_views = get_director_views(target_structure, spans=target_spans)
        order = _compute_round_order(proto, seed, 1)
        return CraftEpisodeState(
            spec=spec,
            seed=seed,
            evaluated_seat_name=eval_seat,
            protocol_version=proto,
            game_state=gs,
            target_director_views=target_views,
            mute_directors=isinstance(scenario_ref, dict) and scenario_ref.get("other_roles") == "muted_directors",
            round_no=1,
            round_order=order,
            round_actor_idx=0,
        )

    def evaluated_seat(self, state: CraftEpisodeState) -> str:
        return state.evaluated_seat_name

    def is_terminal(self, state: CraftEpisodeState) -> bool:
        return (
            state.parse_failed
            or state.round_no > MAX_ROUNDS
            or bool(state.game_state.is_complete())
        )

    def current_actor(self, state: CraftEpisodeState) -> str | None:
        if self.is_terminal(state):
            return None
        if state.round_actor_idx < len(state.round_order):
            return state.round_order[state.round_actor_idx]
        return "Builder"

    def seat_view(self, state: CraftEpisodeState, seat_name: str) -> SeatView:
        gs = state.game_state
        if seat_name in DIRECTORS:
            # Director sees ONLY current board views, OWN target view, and round-start public history!
            hist = list(state.round_start_public_history)
            vis_msgs = tuple(
                {
                    "role": "assistant" if h["speaker"] == seat_name else "user",
                    "content": f"{h['speaker']}: {h['text']}",
                    "round": h["round"],
                    "seat": h["speaker"],
                }
                for h in hist
            )
            return SeatView(
                seat_name=seat_name,
                round_no=state.round_no,
                max_rounds=MAX_ROUNDS,
                visible_messages=vis_msgs,
                extra_visible={
                    "role": "director",
                    "director_id": seat_name,
                    "perspective": DIRECTOR_PERSPECTIVES[seat_name],
                    "current_board_views": gs.get_director_views(),
                    "current_structure": copy.deepcopy(gs.current_structure),
                    "own_target_view": copy.deepcopy(state.target_director_views[seat_name]),
                    "available_blocks": list(gs.available_blocks),
                    "round_no": state.round_no,
                    "public_history": hist,
                },
            )
        elif seat_name == "Builder":
            # Builder sees ONLY current-round Director messages, current board, and 5 oracle candidates!
            mods = load_upstream_modules()
            get_oracle_moves = mods["get_oracle_moves"]
            rng = random.Random(state.spec.structure_index * 1000 + state.round_no)
            oracle_moves = get_oracle_moves(gs, n=5, rng=rng)
            round_msgs = [
                f"{did}: {state.round_director_msgs[did]}"
                for did in ("D1", "D2", "D3")
                if did in state.round_director_msgs and not state.mute_directors
            ]
            return SeatView(
                seat_name="Builder",
                round_no=state.round_no,
                max_rounds=MAX_ROUNDS,
                visible_messages=tuple({"role": "user", "content": m, "round": state.round_no} for m in round_msgs),
                extra_visible={
                    "role": "builder",
                    "current_structure": copy.deepcopy(gs.current_structure),
                    "available_blocks": list(gs.available_blocks),
                    "current_round_discussion": "\n".join(round_msgs),
                    "oracle_moves": oracle_moves,
                    "round_no": state.round_no,
                },
            )
        raise ValueError(f"Unknown CRAFT seat {seat_name!r}")

    def legal_actions_spec(self, state: CraftEpisodeState, seat_name: str) -> dict[str, Any]:
        if seat_name in DIRECTORS:
            return {"format": "<message>natural language instruction (<=35 words, no coordinates or block codes)</message>"}
        view = self.seat_view(state, "Builder")
        return {
            "oracle_candidates": view.extra_visible["oracle_moves"],
            "formats": ["PLACE:block:pos:layer:CONFIRM:reason", "PLACE:block:pos:layer:end:CONFIRM:reason",
                        "REMOVE:pos:layer:CONFIRM:reason", "REMOVE:pos:layer:end:CONFIRM:reason", "CLARIFY:question"],
        }

    def render_turn_prompt(self, state: CraftEpisodeState, seat_name: str) -> tuple[str, list[dict[str, str]]]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        if seat_name in DIRECTORS:
            hist_str = "\n".join(f"- R{h['round']} {h['speaker']}: {h['text']}" for h in ex["public_history"]) or "None (Round 1)"
            system = (
                f"You are Director {seat_name} in CRAFT (3x3x3 collaborative block construction). "
                "Your perspective: " + ex["perspective"] + " "
                "row_0=bottom layer (0), row_1=middle layer (1), row_2=top layer (2), listed left-to-right from YOUR side. "
                "Output concise natural instructions for the Builder inside <message>...</message> (max ~35 words; avoid raw coordinates or two-letter codes)."
            )
            user = (
                f"Round {ex['round_no']} / {MAX_ROUNDS}\n"
                f"CURRENT BOARD STATE:\n{json.dumps(ex['current_structure'])}\n\n"
                f"YOUR PRIVATE TARGET VIEW ({seat_name} only):\n{json.dumps(ex['own_target_view'])}\n\n"
                f"CONVERSATION HISTORY SO FAR:\n{hist_str}\n\n"
                "Provide your natural-language instruction inside <message>...</message>."
            )
            return system, [{"role": "user", "content": user}]
        # Builder prompt (only current round discussion, current state, and 5 oracle candidates).
        oracle_str = _format_oracle_moves(ex["oracle_moves"])
        system = (
            "You are the Builder in CRAFT. You sit facing the board: D1 is to your left ((0,0),(1,0),(2,0)), "
            "D2 is across ((0,0),(0,1),(0,2)), D3 is to your right ((0,2),(1,2),(2,2)). "
            "Choose ONE verified candidate move from CANDIDATE MOVES, or CLARIFY. Use any available instructions."
        )
        user = (
            f"Round {ex['round_no']} / {MAX_ROUNDS}\n"
            f"CURRENT BOARD STATE:\n{json.dumps(ex['current_structure'])}\n\n"
            f"CANDIDATE MOVES (up to 5 valid candidates):\n{oracle_str}\n\n"
            f"DIRECTOR DISCUSSION (Round {ex['round_no']}):\n{ex['current_round_discussion']}\n\n"
            "Output format (exact single line):\n"
            "PLACE:block:position:layer:CONFIRM:reason  OR  REMOVE:position:layer:CONFIRM:reason  OR  CLARIFY:question\n"
            "Copy the block code exactly. For a spanning move insert the second (x,y) just before :CONFIRM:, "
            "without a field name."
        )
        return system, [{"role": "user", "content": user}]

    def parse_action(self, state: CraftEpisodeState, seat_name: str, raw_text: str) -> tuple[Action | None, str | None, str]:
        if not isinstance(raw_text, str) or not raw_text.strip():
            return None, "Empty response", "empty_response"
        try:
            if seat_name in DIRECTORS:
                msg = _parse_director_message_text(raw_text)
                return Action(kind="message", seat=seat_name, name="director_message", payload={"message": msg}), None, "ok"
            mv = _parse_builder_move_text(raw_text)
            # Upstream validates normalized coordinates but executes the original
            # strings as board keys. Normalize whitespace before either step.
            for key in ("position", "span_to"):
                coord = mv.get(key)
                if isinstance(coord, str) and re.fullmatch(r"\s*\(\s*[0-2]\s*,\s*[0-2]\s*\)\s*", coord):
                    mv[key] = re.sub(r"\s+", "", coord)
            return Action(kind="craft_build", seat="Builder", name=str(mv["action"]).lower(), payload=mv), None, "ok"
        except Exception as exc:
            return None, str(exc), "schema_error"

    def format_repair_prompt(self, state: CraftEpisodeState, seat_name: str, error_msg: str) -> str:
        if seat_name in DIRECTORS:
            return f"Invalid message ({error_msg}). Output your instruction inside <message>...</message>."
        return f"Invalid Builder format ({error_msg}). Output PLACE:..., REMOVE:..., or CLARIFY:... on one line."

    def fallback_action(self, state: CraftEpisodeState, seat_name: str, error_msg: str) -> Action | None:
        return None

    def execute_action(self, state: CraftEpisodeState, action: Action) -> CraftEpisodeState:
        if self.is_terminal(state):
            raise RuntimeError("Cannot execute action on terminal CRAFT episode")
        actor = self.current_actor(state)
        if action.seat != actor:
            raise ValueError(f"Expected actor {actor}, got {action.seat}")

        if actor in DIRECTORS:
            msg = str(action.payload["message"])
            # Preserve upstream seat-key overwrite semantics when a Director is drawn repeatedly in resample mode.
            state.round_director_msgs[actor] = msg
            state.round_actor_idx += 1
            if actor == state.evaluated_seat_name:
                state.evaluated_spoke_turns += 1
            state.events.append({
                "kind": "craft_director",
                "round_no": state.round_no,
                "seat": actor,
                "message": msg,
            })
            # In main protocol, all 3 Directors see round_start_public_history; once all Directors finish, append to public_history.
            if state.round_actor_idx >= len(state.round_order):
                # Append unique round messages in round_order without duplicating overwritten ones.
                seen_in_round: set[str] = set()
                for did in state.round_order:
                    if did not in seen_in_round and did in state.round_director_msgs:
                        seen_in_round.add(did)
                        state.public_history.append({"round": state.round_no, "speaker": did, "text": state.round_director_msgs[did]})
            return state

        # Builder step.
        gs = state.game_state
        gs.increment_turn()
        mv = dict(action.payload)
        delivered_to_builder = {} if state.mute_directors else dict(state.round_director_msgs)
        eval_spoke = state.evaluated_seat_name in state.round_director_msgs

        if mv.get("action") == "clarify":
            state.clarifications += 1
            clar = str(mv.get("clarification") or "Please clarify.")
            state.public_history.append({"round": state.round_no, "speaker": "Builder", "text": f"CLARIFY: {clar}"})
            rec = {"round": state.round_no, "action": "clarify", "ok": False, "clarification": clar, "evaluated_spoke": eval_spoke, "delivered_messages": delivered_to_builder}
        else:
            if mv.get("action") == "remove":
                state.removals += 1
            ok, progress_data, struct_ok, side_ok, overall_ok = gs.execute_move(mv)
            if ok:
                state.successful_moves += 1
                fb_txt = f"Executed {mv.get('action')} {mv.get('block', '')} at {mv.get('position')} layer {mv.get('layer')}."
            else:
                state.failed_moves += 1
                fb_txt = f"FAILED move ({progress_data.get('error', 'invalid')})."
            state.public_history.append({"round": state.round_no, "speaker": "Builder", "text": fb_txt})
            rec = {
                "round": state.round_no,
                "action": mv.get("action"),
                "move": mv,
                "ok": bool(ok),
                "structure_placement": bool(struct_ok),
                "side_placement": bool(side_ok),
                "overall_progress_after": gs.progress_tracker.calculate_progress(gs.current_structure)["overall_progress"],
                "evaluated_spoke": eval_spoke,
                "delivered_messages": delivered_to_builder,
            }

        state.turn_records.append(rec)
        state.events.append({"kind": "craft_builder", **rec})

        # Advance round.
        state.round_no += 1
        state.round_director_msgs = {}
        state.round_actor_idx = 0
        state.round_start_public_history = list(state.public_history)
        if not self.is_terminal(state):
            state.round_order = _compute_round_order(state.protocol_version, state.seed, state.round_no)
        else:
            self._append_terminal_event(state)
        return state

    def advance_non_evaluated(self, state: CraftEpisodeState, partner_controller: Any) -> list[Event]:
        emitted: list[Event] = []
        while not self.is_terminal(state):
            actor = self.current_actor(state)
            if actor is None or actor == state.evaluated_seat_name:
                break
            if not callable(partner_controller):
                raise ValueError("CRAFT requires an explicit partner controller")
            act = partner_controller(state, actor)
            if act is None:
                if not state.parse_failed:
                    self.record_parse_failure(state, actor, f"{actor}: no action")
                break
            self.execute_action(state, act)
            emitted.append(Event(kind="partner_action", round_no=state.round_no, seat=actor, data=dict(act.payload)))
        return emitted

    def record_parse_failure(self, state: CraftEpisodeState, seat_name: str, reason: str) -> None:
        state.parse_failed = True
        state.parse_failure_reason = reason
        state.events.append({"kind": "craft_parse_failure", "seat": seat_name, "round": state.round_no, "reason": reason})
        self._append_terminal_event(state)

    def _append_terminal_event(self, state: CraftEpisodeState) -> None:
        if any(e.get("kind") == "craft_terminal" for e in state.events):
            return
        metrics = state.game_state.progress_tracker.calculate_progress(state.game_state.current_structure)
        state.events.append({
            "kind": "craft_terminal",
            "overall_progress": float(metrics["overall_progress"]),
            "completion_percentage": float(metrics["completion_percentage"]),
            "iou_score": float(metrics["iou_score"]),
            "position_accuracy": float(metrics["position_accuracy"]),
            "parse_failed": state.parse_failed,
        })

    def score(self, state: CraftEpisodeState) -> dict[str, Any]:
        metrics = state.game_state.progress_tracker.calculate_progress(state.game_state.current_structure)
        overall = None if state.parse_failed else float(metrics["overall_progress"])
        if state.parse_failed:
            term = "parse_failed"
        elif state.game_state.is_complete():
            term = "target_achieved"
        else:
            term = "max_rounds_20"

        return {
            "primary_score": overall,
            "passed": None if overall is None else (overall >= 0.95),
            "termination_reason": term,
            "effective_decisions": state.evaluated_spoke_turns,
            "parse_failed": state.parse_failed,
            "failure_reason": state.parse_failure_reason,
            "auxiliary_metrics": {
                "completion_percentage": float(metrics["completion_percentage"]),
                "iou_score": float(metrics["iou_score"]),
                "position_accuracy": float(metrics["position_accuracy"]),
                "blocks_placed_correctly": int(metrics["blocks_placed_correctly"]),
                "blocks_total_target": int(metrics["blocks_total_target"]),
                "failed_moves": state.failed_moves,
                "clarifications": state.clarifications,
                "removals": state.removals,
                "successful_moves": state.successful_moves,
                "turns_taken": len(state.turn_records),
                "evaluated_spoke_turns": state.evaluated_spoke_turns,
                "complexity": state.spec.complexity,
            },
            "trace_metadata": {
                "structure_id": state.spec.structure_id,
                "complexity": state.spec.complexity,
                "evaluated_seat": state.evaluated_seat_name,
                "protocol_version": state.protocol_version,
            },
            "events": list(state.events),
        }

    def shell_projection(self, state: CraftEpisodeState, seat_name: str, step: int) -> dict[str, Any]:
        view = self.seat_view(state, seat_name)
        ex = view.extra_visible
        events = [
            {"id": i + 1, "kind": "message", "speaker": h["speaker"], "text": h["text"]}
            for i, h in enumerate(ex["public_history"])
        ]
        return {
            "context": {"seat": seat_name, "round": step, "people": ["D1", "D2", "D3", "Builder"]},
            "history": [{"role": m["role"], "content": m["content"]} for m in view.visible_messages],
            "events": events,
            "task": f"CRAFT {seat_name}: perspective={ex['perspective']}",
            "parameters": {
                "director_id": seat_name,
                "perspective": ex["perspective"],
                "current_structure": ex["current_structure"],
                "own_target_view": ex["own_target_view"],
                "round_no": ex["round_no"],
            },
        }

    def feedback_cursor(self, state: CraftEpisodeState) -> int:
        return len(state.turn_records)

    def h_prediction_schema(self, state: Any = None) -> dict[str, Any]:
        return {
            "default_target_actor": "Builder",
            "predicted_fields": {
                "builder_next_action": "place | remove | clarify",
            },
            "observation_source": "Builder's visible round outcome in public_history (placed/removed/clarified/failed)",
            "match_condition": "Exact match on Builder's action type in this round (1.0)",
            "timeout_point": "Structure completion or 20 rounds",
        }

    def extract_observable_feedback(
        self,
        state: CraftEpisodeState,
        seat_name: str,
        pending_prediction: dict[str, Any],
        actual_own_action: Action | None,
    ) -> dict[str, Any]:
        if pending_prediction.get("condition_invalidated_at_commit"):
            return {"status": "invalidated_condition", "observed": None, "matched": None, "match_score": None, "detail": "Own action differed from condition"}
        if len(state.turn_records) <= pending_prediction.get("feedback_cursor", 0):
            return {"status": "unobservable", "observed": None, "matched": None, "match_score": None, "detail": "Builder has not acted yet"}
        last_b = state.turn_records[pending_prediction.get("feedback_cursor", 0)]
        pred_fields = pending_prediction.get("predicted_fields") or {}
        pred_act = str(pred_fields.get("builder_next_action") or "").strip().lower()
        actual_act = str(last_b.get("action") or "").lower()
        matched = pred_act == actual_act
        return {
            "status": "observed",
            "observed": {"builder_next_action": actual_act, "ok": last_b.get("ok")},
            "matched": matched,
            "match_score": 1.0 if matched else 0.0,
            "detail": f"predicted={pred_act}, observed={actual_act}",
        }

    def recompute_score_from_events(self, events: list[dict[str, Any]], metadata: dict[str, Any]) -> dict[str, Any]:
        term = next((e for e in reversed(events) if e.get("kind") == "craft_terminal"), None)
        if not term or term.get("parse_failed"):
            return {"primary_score": None}
        return {"primary_score": float(term["overall_progress"])}
