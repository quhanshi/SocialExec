"""Existing Social-ToM agents, each driven by this study's journal and seat boundary."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json

from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter
from socialrsi.workspace.hanabi_faces import visible_move
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.local_baselines import player_seed
from socialrsi.experiments.social_tom_prefix import BENCHMARKS

from .common import EFFORT, MAX_CALLS, MAX_TOKENS, MAX_TOOLS, MODEL, digest, encode, require
from .design import ALIASES
from .games import advance, opening


def stable_messages(messages):
    # The native CodeAct harness includes runtime jitter in a tool receipt.
    # Wall time is not part of a move or of the private Python result.
    stable = deepcopy(messages)
    for msg in stable:
        body = msg.get("content", "")
        if msg.get("role") == "user" and body.startswith("Python result "):
            content = body.removeprefix("Python result ")
            result, end = json.JSONDecoder().raw_decode(content)
            result.pop("python_exec_s", None)
            msg["content"] = "Python result " + encode(result) + content[end:]
    return stable


@dataclass(frozen=True)
class NativePrompt:
    system: str
    history: list
    tag: str
    fixture: object
    kind: str = "game_adapter"
    allow_python: bool = False

    def messages(self):
        return [{"role": "system", "content": self.system}, *self.history]

    def scripted(self):
        return self.fixture(
            MODEL,
            self.system,
            deepcopy(self.history),
            reasoning_effort=EFFORT,
            max_tokens=MAX_TOKENS,
            tag=self.tag,
        )["text"]


class NoResponse(Exception):
    pass


def run(task, ask, image):
    name, arm, seat = task.benchmark, task.arm, task.evaluated_seat
    turns = []
    fixture = getattr(BENCHMARKS[name], f"make_scripted_{name}_model")()

    def chat(
        model,
        system,
        messages,
        tools=None,
        *,
        reasoning_effort=None,
        max_tokens=None,
        _role="evaluated",
        tag=None,
    ):
        nonlocal calls
        require(
            model == task.model
            and reasoning_effort == task.effort
            and max_tokens == MAX_TOKENS
            and not tools
            and _role == "evaluated"
            and calls < MAX_CALLS,
            "external method budget mismatch",
        )
        calls += 1
        prompt = NativePrompt(system, stable_messages(messages), tag, fixture,
                              allow_python=arm in ("CodeAct", "CodeActMemory"))
        answer = ask(f"turn/{turn}/{calls}", prompt, lambda r: bool(r["text"].strip()), turn=turn)
        if answer is None:
            raise NoResponse
        return answer

    actor = build_social_tom_agent(
        method_id=ALIASES[arm],
        benchmark=name,
        episode_key="private",
        seat_name=seat,
        model=task.model,
        reasoning_effort=task.effort,
        call_model=chat,
        docker_image=image,
        budget_policy=task.budget_policy,
        actor_seed=player_seed(name, task.item_id, seat, task.repeat),
    )
    try:
        with opening(task) as (game, state):
            if name == "hanabi":
                game = HanabiAdapter()
            while not game.is_terminal(state):
                ask.checkpoint()
                turn, calls = len(turns) + 1, 0
                view = game.seat_view(state, seat).extra_visible
                public = game.workspace_moves(state, seat)
                try:
                    agent = actor.decide_turn(
                        adapter=game, state=state, seat_name=seat, turn_idx=turn, tag_prefix="private"
                    )
                except NoResponse:
                    return dict(score=None, failure="missing_response", turn=turn, turns=turns)
                if agent.action is None or agent.used_fallback:
                    return dict(score=None, failure="invalid_decision", turn=turn, turns=turns)
                require(
                    agent.budget["model_calls"] == calls <= MAX_CALLS
                    and agent.budget["tool_calls"] <= MAX_TOOLS,
                    "agent exceeded budget",
                )
                advance(game, state, seat, agent.action.payload)
                move = visible_move(game, agent.action.payload)
                feedback = game.workspace_moves(state, seat)[len(public) :]
                row = dict(
                    turn=turn,
                    move=move,
                    feedback=feedback,
                    visible=view,
                    model_calls=calls,
                    audit=agent.audit,
                    call_records=agent.call_records,
                    tools=agent.audit.get("python", []),
                    repaired=agent.repair_attempted,
                )
                ask.cache(f"boundary/{turn}", digest([view, move, feedback]), lambda: move)
                turns.append(row)
            terminal = []
            if hasattr(actor, "hyp_module") and turns:
                terminal, _ = actor.hyp_module.evaluate_pending(
                    adapter=game, state=state, seat_name=seat, turn_idx=len(turns)
                )
            raw = game.score(state)
            require(raw["primary_score"] is not None and not raw.get("parse_failed"), "missing score")
            return dict(
                score=raw["primary_score"],
                termination=raw["termination_reason"],
                turns=turns,
                auxiliary=raw["auxiliary_metrics"],
                opening=task.opening_sha256,
                terminal_feedback=terminal,
                revisions=[],
                policy_runs=[],
            )
    finally:
        if hasattr(actor, "close"):
            actor.close()
