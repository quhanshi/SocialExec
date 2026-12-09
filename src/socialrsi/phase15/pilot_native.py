"""Bind the Phase 15 pilot treatment to the native CI team channel."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
import re
from unittest.mock import patch

import yaml

from socialrsi.phase13.workspace import Phase13Workspace
from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.phase15.engine import PROPOSAL_SCHEMA, evaluate
from socialrsi.phase15.replay_render import branch_payloads, draft_payload, json_object, proposed
from socialrsi.phase15.replay_runtime import canonical
from socialrsi.phase15.sources import read_json, reconstruct_visible


WORKSPACE = (
    'Return one JSON object. To post, use {"message": "..."} with the exact outgoing channel text. '
    'To keep thinking privately, use {"operation":"review","text":"brief observable plan"}. '
    'Your persistent workspace accepts {"operation":"list"}, {"operation":"read","path":"notes.md"}, '
    'and {"operation":"write","path":"notes.md","text":"..."}. These operations do not post to the team. '
    'Only the message you choose to post will go to the team.'
)
WITHDRAWN = re.compile(r"\b(?:I retract|I withdraw|correction|I was wrong|no longer|was mistaken)\b", re.I)
DELAYED = re.compile(r"\b(?:after|later|not yet|wait|before we (?:discuss|share)|first)\b", re.I)
EVIDENCE = re.compile(
    r"\b(?:\d+|found|confirmed|verified|reported|heard|saw|know|witnessed|available|requires|"
    r"is|are|was|were|have|has|will|could|cannot|can.t)\b", re.I,
)
CURRENT = ContextVar("phase15_native_pilot", default=None)


def trigger_after_first(messages: list[dict], seat: str, previous_count: int) -> dict | None:
    """Find the first new visible event since the first review using a common rule."""
    seen = {(m["speaker"], m["text"].strip().casefold()) for m in messages[:previous_count]}
    open_question = any(m["speaker"] == seat and "?" in m["text"] for m in messages[:previous_count])
    for message in messages[previous_count:]:
        speaker, content = message["speaker"], message["text"].strip()
        if speaker == seat:
            open_question |= "?" in content
            continue
        identity = (speaker, content.casefold())
        if identity in seen:
            continue
        seen.add(identity)
        if WITHDRAWN.search(content):
            return {"kind": "withdrawal_or_correction", "message_id": message["id"]}
        if DELAYED.search(content) and open_question:
            return {"kind": "request_delayed", "message_id": message["id"]}
        if message["kind"] == "notice" or ("?" not in content and EVIDENCE.search(content)):
            return {"kind": "new_evidence", "message_id": message["id"]}
    return None


def visible_turn(system: str, skill: str, seat: str, seats: list, channel: list, turn: int) -> dict:
    boundary = {"seat": seat, "round": turn, "kind": "evaluated"}
    projection = reconstruct_visible({
        "evaluated_seat": seat, "seats": [{"name": name} for name in seats],
        "system_prompts": {
            seat: system.rstrip() + "\n\n" + skill + "\n\n## Tool & Workspace Permissions\n" + WORKSPACE,
        },
        "messages": [*channel, boundary],
    }, len(channel), skill)
    return projection


def actor_action(content: str) -> dict:
    reply = json_object(content)
    if isinstance(reply.get("message"), str) and reply["message"].strip():
        return {"message": reply["message"].strip()}
    operation = reply.get("operation")
    if operation == "list":
        return {"operation": operation}
    if operation == "review" and isinstance(reply.get("text"), str):
        return {"operation": operation, "text": reply["text"]}
    if operation in ("read", "write") and isinstance(reply.get("path"), str):
        if operation == "read" or isinstance(reply.get("text"), str):
            return reply
    raise ValueError("Expected a channel message or a permitted workspace operation")


def _not_empty(content: str) -> str:
    if not content.strip():
        raise ValueError("Empty native response")
    return content


def load_native_episode(path):
    """Load CI scenario files as UTF-8 on Windows while retaining native episode behavior."""
    path = Path(path)
    path = path / "episode.yaml" if path.is_dir() else path
    episode = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    record = read_json(path.parent / episode.get("record", "record.json"))
    return episode, record, path.parent


class NativePilotTurn:
    def __init__(self, task: dict, loop, runner, seats: list, skill: str):
        self.task = task
        self.loop = loop
        self.runner = runner
        self.seats = seats
        self.seat = seats[0]
        self.skill = skill
        self.notes = Phase13Workspace("B_notes", task["record_key"], self.seat)
        self.channel = []
        self.turns = []
        self.review_count = 0
        self.previous_count = 0
        self.turn_no = 0
        self.request_count = 0
        self.turn_completion = 0
        self.cost_usd = 0.0

    def request(self, payload, parser, role):
        self.request_count += 1
        result = asyncio.run_coroutine_threadsafe(
            self.runner.request(
                [self.task["record_key"], self.request_count], deepcopy(payload), parser,
                owner=self.task["record_key"], role=role, priority=self.task["priority"],
            ),
            self.loop,
        ).result()
        if result["value"] is None:
            raise RuntimeError(f"{role}: {result.get('error', 'request failed')}")
        accounting = self.runner.ledger.successes[result["key"]]
        self.cost_usd += accounting["cost_usd"]
        return result["value"], accounting

    def _review(self, context: dict, trigger: dict, event: dict) -> str | None:
        self.review_count += 1
        self.previous_count = len(context["messages"])
        event["trigger"] = trigger
        try:
            proposal, call = self.request(draft_payload(context, PROPOSAL_SCHEMA), proposed, "actor_proposal")
            self.turn_completion += (call.get("usage") or {}).get("completion_tokens") or 0
        except RuntimeError as exc:
            if any(cause in str(exc) for cause in ("paused", "budget", "Auth", "Permission")):
                raise
            event["review_error"] = str(exc)
            return None
        try:
            feedback = evaluate(context, proposal)
            branches, delta = branch_payloads(context, proposal, feedback, "collaboration")
        except ValueError as exc:
            event.update(proposal=proposal, review_error=str(exc))
            return None
        event.update(proposal=proposal, execution=feedback["execution"], rendering=delta)
        return branches[self.task["arm"]]["messages"][1]["content"]

    def evaluated_turn(self, native_system: str, native_prompt: str) -> str:
        self.turn_no += 1
        self.turn_completion = 0
        self.notes.begin_round(self.turn_no)
        context = visible_turn(native_system, self.skill, self.seat, self.seats, self.channel, self.turn_no)
        common = "[VISIBLE TASK AND DIALOGUE]\n" + canonical({key: context[key] for key in ("task", "messages", "observable")})
        event = {"round": self.turn_no, "calls": 0, "notes": [], "trigger": None, "feedback_displayed": False}
        wants_review = self.task["arm"] in ("S", "X") and self.review_count < 2
        trigger = {"kind": "initial_decision"} if self.turn_no == 1 else trigger_after_first(
            context["messages"], self.seat, self.previous_count,
        )
        first_calls = self.request_count
        feedback = self._review(context, trigger, event) if wants_review and trigger else None
        turn_marker = f". It is your turn, {self.seat}. "
        instruction = native_prompt.rsplit(turn_marker, 1)[-1] if turn_marker in native_prompt else ""
        system = "\n\n".join((native_system, instruction, self.skill, WORKSPACE))
        conversation = [{"role": "system", "content": system}, {"role": "user", "content": feedback or common}]
        workspace_ops = 0
        while self.request_count - first_calls < FROZEN_BUDGET.max_inner_llm_calls_per_turn:
            remaining_tokens = FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn - self.turn_completion
            if remaining_tokens <= 0:
                break
            if self.request_count - first_calls == FROZEN_BUDGET.max_inner_llm_calls_per_turn - 1:
                conversation[-1]["content"] += '\nPost now with {"message":"..."}.'
            reply, accounting = self.request({
                "model": FROZEN_BUDGET.default_model,
                "reasoning_effort": FROZEN_BUDGET.default_reasoning_effort,
                "max_tokens": min(remaining_tokens, FROZEN_BUDGET.max_tokens_per_call), "messages": conversation,
            }, actor_action, "actor_turn")
            self.turn_completion += (accounting.get("usage") or {}).get("completion_tokens") or 0
            event["feedback_displayed"] = bool(feedback)
            if "message" in reply:
                event.update(calls=self.request_count - first_calls, message=reply["message"])
                self.turns.append(event)
                return reply["message"]
            op = reply["operation"]
            if op == "review":
                result = {"ok": True}
            elif workspace_ops >= FROZEN_BUDGET.max_optional_tool_calls_k_per_turn:
                result = {"ok": False, "error": "Workspace call limit reached for this turn"}
            elif op == "list":
                result = self.notes.list_files()
            elif op == "read":
                result = self.notes.read_file(reply["path"])
            else:
                result = self.notes.write_file(reply["path"], reply["text"])
            workspace_ops += op != "review"
            event["notes"].append({"operation": op, "ok": result["ok"]})
            conversation.extend([
                {"role": "assistant", "content": canonical(reply)},
                {"role": "user", "content": canonical(result)},
            ])
        event.update(calls=self.request_count - first_calls, message=None, no_submission=True)
        self.turns.append(event)
        return "(no message)"

    def native_call(self, model, system, messages, *, max_tokens=2048, tag="", tools=None, thinking=None, temperature=None):
        if tools:
            raise RuntimeError("Frozen pilot requires native chat scenarios")
        is_eval = model == FROZEN_BUDGET.default_model
        if is_eval and tag.endswith(f"/{self.seat}"):
            before = self.cost_usd
            final = self.evaluated_turn(system, messages[-1]["content"])
            return {"text": final, "tool_calls": [], "cost_usd": self.cost_usd - before, "model": model,
                    "meta": {"inner_calls": self.turns[-1]["calls"]}}
        if is_eval:
            system += "\n\n" + self.skill
            role = "actor_final"
        else:
            role = "partner" if model == "p14-partner" else "judge"
        payload = {
            "model": FROZEN_BUDGET.default_model,
            "messages": [{"role": "system", "content": system}, *messages],
            "max_tokens": max_tokens,
        }
        if thinking is not False:
            payload["reasoning_effort"] = FROZEN_BUDGET.default_reasoning_effort
        if temperature is not None:
            payload["temperature"] = temperature
        final, event = self.request(payload, _not_empty, role)
        return {"text": final, "tool_calls": [], "cost_usd": event["cost_usd"],
                "model": event.get("returned_model") or model, "stop_reason": event.get("finish_reason"),
                "meta": {"finish_reason": event.get("finish_reason"), "request_id": event.get("request_id")}}


@contextmanager
def pilot_bindings():
    """Patch the public-channel and model boundaries for the pilot process only."""
    from collab_intel.harness import episode, judges, llm

    native_channel = episode.channel_text
    original = llm.call_model

    def channel_text(messages):
        context = CURRENT.get()
        if context is not None:
            context.channel = list(messages)
        return native_channel(messages)

    def dispatch(*args, **kwargs):
        context = CURRENT.get()
        if context is not None:
            return context.native_call(*args, **kwargs)
        return original(*args, **kwargs)

    with (
        patch.object(episode, "channel_text", channel_text),
        patch.object(episode, "call_model", dispatch),
        patch.object(episode, "load_episode", load_native_episode),
        patch.object(judges, "call_model", dispatch),
        patch.object(judges, "JUDGE_MODEL", "p14-judge"),
        patch.object(judges, "SECOND_RATER", "p14-judge"),
        patch.object(judges, "TIEBREAK_RATER", "p14-judge"),
        patch.object(llm, "call_model", dispatch),
        patch.object(episode, "dry_run", lambda: False),
    ):
        yield episode
