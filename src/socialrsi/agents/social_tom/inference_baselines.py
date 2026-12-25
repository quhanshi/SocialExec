"""Frozen-backbone harness adaptations. Every private state lives for one episode."""
from __future__ import annotations

import json
from socialrsi.workspace.hanabi_faces import visible_move
import re

from socialrsi.core.turn_protocol import ActionSpec
from .local_baselines import python_session
from .methods import TurnBudgetMeter, extract_json_object, method_alias
from .turn_utils import TurnDecisionResult

_CODE = re.compile(r"\x60{3}(?:python|py)\s*\n(.*?)\x60{3}", re.S | re.I)
_SUBMIT = ActionSpec("submit", "Choose one native move.", {
    "type": "object", "properties": {"action": {"type": "object"}}, "required": ["action"]
}, ends_turn=True)
_STRUCTURED = (
    "Give exactly one object with four fields in this order. opponent_pattern is a short description "
    "inferred from completed rounds. opponent_next_action predicts the opponent's choice in this "
    "simultaneous round. my_best_action is the best response for your role. final_action is the "
    "choice to commit. The last three fields must each be integer 0 or 1. No other fields."
)
_PYTHON = (
    "You may respond with one fenced python block. It runs in an isolated Python interpreter. "
    "obs is the current seat observation as a Python dict. Use print for intermediate results. "
    "Call submit(action_dict) in Python to commit an action, or answer directly with the native JSON. "
    "No external tools, file inputs, hidden state or game simulator are available. "
)


def public_ct(view):
    """A hypothetical other player does not know the focal goal or payoff."""
    me = view["player"]
    return {
        "player": "P1" if me == "P0" else "P0", "board": view["board"],
        "color_names": view["color_names"], "initial_chips": view["opponent_initial_chips"],
        "other_initial_chips": view["own_initial_chips"], "total_chip_pool": view["total_chip_pool"],
        "public_history": view["public_history"], "actions_elapsed": view["actions_elapsed"],
        "max_actions": view["max_actions"],
    }


def _mycroft_turn(view):
    """Provide positive marks and the public transition, not the engine's plausible sets."""
    d = {k: view[k] for k in ("observer_player", "life_tokens", "information_tokens",
                              "deck_size", "fireworks", "discard_pile", "partner_hand")}
    for key in ("own_card_knowledge", "partner_card_knowledge"):
        d[key] = [{k: slot[k] for k in ("color", "rank")} for slot in view[key]]
    d["recent_actions"] = view["recent_public_moves"][-2:]
    return (f"Visible state {json.dumps(d, separators=(',', ':'))}\n"
            f"LEGAL MOVES:\n{json.dumps(view['legal_moves'])}\n"
            "Return the chosen native move and optionally a short private _memory string.")


def _structured(raw, role):
    obj = extract_json_object(raw) or {}
    fields = ("opponent_next_action", "my_best_action", "final_action")
    if (not isinstance(obj.get("opponent_pattern"), str) or not obj["opponent_pattern"].strip()
            or any(type(obj.get(k)) is not int or obj[k] not in (0, 1) for k in fields)):
        return None, {}
    report = {k: obj[k] for k in ("opponent_pattern", *fields)}
    report["role_consistent"] = obj["my_best_action"] == (obj["opponent_next_action"] ^ int(role == "hider"))
    report["followed_best"] = obj["my_best_action"] == obj["final_action"]
    return {"action": obj["final_action"]}, report


class InferenceAgent:
    def __init__(self, method_id, *, call_model, model, reasoning_effort, budget_policy,
                 docker_image, semaphore, seed):
        self.method_id, self.chat, self.model = method_id, call_model, model
        self.effort, self.budget = reasoning_effort, budget_policy
        self.image, self.semaphore, self.seed = docker_image, semaphore, seed
        self.note = ""
        self.dialog = []
        self.session = None
        self._parse = None
        self._submitted = None

    def close(self):
        if self.session is not None:
            self.session.close()
            self.session = None

    def _submit(self, name, args):
        if (self._parse is None or self._submitted is not None or name != "submit"
                or not isinstance(args.get("action"), dict)):
            return {"ok": False, "output": "Expected submit(action_dict)"}
        action, error, _ = self._parse(json.dumps(args["action"]))
        if action is None:
            return {"ok": False, "output": str(error)[:400]}
        self._submitted = action
        return {"ok": True, "ended_turn": True, "output": "Move recorded."}

    def _run_code(self, code, obs, turn_idx):
        init = ""
        if self.session is None:
            self.session = python_session(self.image, self.semaphore, action_specs=(_SUBMIT,),
                                          action_handler=self._submit)
            # Independent restarts must not repeat the same opening coin every turn.
            init = f"import random as _rng\n_rng.seed({int(self.seed) + turn_idx - 1})\n"
        prefix = init + f"obs = {obs!r}\n"
        return self.session.run_code(prefix + code)

    def decide_turn(self, *, adapter, state, seat_name, turn_idx, tag_prefix):
        method = self.method_id
        view = adapter.seat_view(state, seat_name).extra_visible
        system, messages = adapter.render_turn_prompt(state, seat_name)
        meter = TurnBudgetMeter(self.budget)
        audit = {}
        self._submitted = None
        self._parse = lambda text: adapter.parse_action(state, seat_name, text)

        def ask(stage, prompt, history, auxiliary=False):
            maximum = meter.next_max_tokens(prompt, history)
            if maximum is None:
                return None
            tag = f"{tag_prefix}/t{turn_idx}_{method}_{stage}"
            resp = self.chat(self.model, prompt, history, tools=None, reasoning_effort=self.effort,
                             max_tokens=maximum, _role="evaluated", tag=tag)
            row = meter.record_response(stage=stage, raw_resp=resp, is_auxiliary=auxiliary, tag=tag)
            row.update(requested_effort=self.effort, requested_max_tokens=maximum)
            return str(resp.get("text") or "")

        is_code = method in ("codeact", "codeact_memory")
        if method in ("sherlock_hanabi", "mycroft_hanabi", "notes_only"):
            system = system.replace("Output STRICT JSON matching one of the legal moves.",
                "Output one JSON object. Its action fields must exactly match a legal move. "
                "Additional private fields beginning with '_' are stripped before submission.")
            messages[-1]["content"] = messages[-1]["content"].replace(
                "pick exact JSON object matching one entry", "match one entry's action fields")
        if method == "k_level_ct":
            if not meter.can_call_auxiliary():
                raise ValueError("KR needs a prediction call and a decision call")
            public = public_ct(view)
            prediction = ask("k1", system + (
                " Simulate the specified player at level 1. Neither private goal is given. Infer a "
                "plausible goal from public offers and predict the allocation this player would seek. "
                "Return JSON with inferred_goal, desired_holding and likely_response."),
                [{"role": "user", "content": json.dumps(public)}], True)
            audit["other_level_1"] = extract_json_object(prediction or "")
            system += " Choose your own level-2 move using the fallible prediction of the other player."
            messages[-1]["content"] += "\nOther player's estimated plan: " + (prediction or "unavailable")
        elif method == "structured_rhs":
            messages[-1]["content"] = messages[-1]["content"].split("Output STRICT JSON")[0] + _STRUCTURED
            system += " " + _STRUCTURED
        elif method == "sherlock_hanabi":
            # The native prompt already includes positive and negative clue constraints.
            messages[-1]["content"] += (
                "\nUse the plausible ranks and colors, multiplicities, discards, stacks and visible hand "
                "to estimate each own slot's probability of being playable. Compare the legal moves by "
                "expected team benefit, including partner responses. Include _play_probabilities in slot "
                "order and _ratings in legal move order (each rating from -1 to 1) alongside the chosen "
                f"move. Final round flag: {view['deck_size'] == 0}."
            )
        elif method == "mycroft_hanabi":
            system += (" Track clues and exclusions across the conversation yourself. Account for slot "
                       "shifts after plays/discards. Include a private _memory with your updated card state.")
            messages = [*self.dialog, {"role": "user", "content": _mycroft_turn(view)}]
        elif method == "notes_only":
            system += (" Add a private _memory string of at most 1600 characters alongside the action. "
                       "It replaces your previous note on the next decision.")
            messages[-1]["content"] += "\nYour previous private note: " + json.dumps(self.note)
        elif is_code:
            system = system.split("Output STRICT JSON")[0].split("Respond with STRICT JSON")[0]
            system += " " + _PYTHON + ("Python state persists across your turns. You can inspect globals() for earlier helpers." if method == "codeact_memory"
                                     else "Python state is reset each turn.")
            messages[-1]["content"] = (messages[-1]["content"]
                .replace("Output STRICT JSON only:", "Move format:")
                .replace("Output STRICT JSON for ONE legal move", "Direct move format")
                .replace("pick exact JSON object matching one entry", "choose one entry"))
            messages[-1]["content"] += ("\nYou can also send a Python block instead of the direct JSON move."
                                         "\nAvailable obs keys in Python: " + ", ".join(sorted(view)))
        else:
            raise ValueError(f"Unknown inference baseline {method}")

        action, error, category, repaired = None, "Budget exhausted", "budget", False
        raw = ""
        cap = min(self.budget.max_private_steps_per_turn or 8, self.budget.max_tool_calls_per_turn or 8)
        try:
            while meter.remaining_calls():
                stage = "repair" if repaired else "decision"
                raw = ask(stage, system, messages)
                if raw is None:
                    raw = ""
                    break
                block = _CODE.search(raw) if is_code and not repaired else None
                if block and meter.tool_calls < cap:
                    code = block[1]
                    info = self._run_code(code, view, turn_idx)
                    meter.tool_calls += 1
                    if info.get("sandbox_error"):
                        raise RuntimeError(f"CodeAct isolation failed: {info.get('stderr')}")
                    receipt = {k: info.get(k) for k in ("ok", "stdout", "stderr", "timed_out", "python_exec_s")}
                    audit.setdefault("python", []).append({"code": code, **receipt})
                    if self._submitted is not None:
                        action, error, category = self._submitted, None, "ok"
                        break
                    if info.get("timed_out"):
                        self.close()
                    suffix = ("\nReturn a direct JSON move now." if meter.tool_calls >= cap
                              or meter.remaining_calls() <= 1 else "")
                    messages = [*messages, {"role": "assistant", "content": raw},
                                {"role": "user", "content": "Python result " + json.dumps(receipt) + suffix}]
                    continue
                obj = extract_json_object(raw) or {}
                if method == "structured_rhs":
                    payload, report = _structured(raw, view["role"])
                    if payload is None:
                        action, error, category = None, _STRUCTURED, "schema_error"
                    else:
                        audit["structured"] = report
                        action, error, category = self._parse(json.dumps(payload))
                else:
                    action, error, category = self._parse(raw)
                if action:
                    if method in ("notes_only", "mycroft_hanabi"):
                        value = obj.get("_memory")
                        self.note = value[:1600] if isinstance(value, str) else ""
                        audit["note_chars"] = len(self.note)
                        if method == "mycroft_hanabi":
                            self.dialog.extend([{"role": "user", "content": _mycroft_turn(view)},
                                                {"role": "assistant", "content": json.dumps(
                                                    {**visible_move(adapter, action.payload), "_memory": self.note})}])
                    elif method == "sherlock_hanabi":
                        audit["play_probabilities"] = obj.get("_play_probabilities")
                        audit["ratings"] = obj.get("_ratings")
                        audit["complete_annotations"] = all(
                            isinstance(values, list) and len(values) == size
                            and all(type(x) in (float, int) and low <= x <= 1 for x in values)
                            for values, size, low in (
                                (audit["play_probabilities"], len(view["own_card_knowledge"]), 0),
                                (audit["ratings"], len(view["legal_moves"]), -1)))
                    break
                if repaired or not meter.remaining_calls():
                    break
                repaired = True
                repair = (_STRUCTURED if method == "structured_rhs" else
                          adapter.format_repair_prompt(state, seat_name, error or "Invalid move"))
                messages = [*messages, {"role": "assistant", "content": raw},
                            {"role": "user", "content": repair}]
        finally:
            self._parse = None
            if method == "codeact":
                self.close()
        fallback = False
        if action is None:
            action = adapter.fallback_action(state, seat_name, error or "No valid action")
            fallback = action is not None
        audit["submitted_action"] = {"name": action.name, "payload": action.payload} if action else None
        return TurnDecisionResult(method, method_alias(method), seat_name, turn_idx, raw, action,
                                  error, category, repaired, fallback, meter.as_budget_dict(),
                                  meter.call_records, audit)
