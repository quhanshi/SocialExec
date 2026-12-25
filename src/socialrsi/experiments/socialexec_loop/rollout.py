"""Thin native adapter. The environment never chooses between program versions."""
import json
from socialrsi.experiments.socialexec_study import games
from socialrsi.experiments.socialexec_study.decision import new_feedback, legal
from .plan import require, dump, sha
from .prompt import observation, messages, public_only
from .workspace import Workspace


class InvalidReview(RuntimeError):
    pass


def episode(job, ask=None, event=lambda *a: None):
    task = job.data
    name, seat = task.benchmark, task.evaluated_seat
    direct = ask is None
    turns = []
    with games.opening(task) as (game, state), Workspace(task, direct) as ws:
        while not game.is_terminal(state):
            turn = len(turns) + 1
            require(turn <= 100 and game.current_actor(state) == seat, "invalid turn")
            obs = observation(game, state, seat, turn)
            result = ws.send("begin", obs)
            ws.verify(result)
            review, attempts = None, []
            if result["request"]:
                require(not direct, "direct policy made a model request")
                review = result
                error = None
                for trial in range(3):
                    prompt = messages(name, obs, review, ws.active, ws.previous, error)
                    content = ask(job.scenario, turn, trial, prompt)
                    error = "Invalid JSON or output too long. Return one concise JSON decision."
                    try:
                        reply = json.loads(content, parse_constant=lambda _: None)
                        if not isinstance(reply, dict) or len(dump(reply).encode()) > 8000:
                            raise ValueError("unexpected answer size")
                    except (ValueError, TypeError, RecursionError):
                        attempts.append({"issue": error})
                        continue
                    result = ws.send("answer", reply)
                    if result.get("rejected"):
                        error = result["rejected"] + ". Return a valid decision. You can use reset and run."
                        attempts.append({"issue":error})
                        continue
                    ws.verify(result, reply)
                    attempts.append({"reply":reply, "prompt_sha256":sha(dump(prompt))})
                    break
                else:
                    raise InvalidReview(f"{job.scenario} turn {turn}: no valid answer after three attempts")
            require(result["turn"] == turn and not result["request"], "no action committed")
            move = result["move"]
            require(legal(name, obs["state"], move), "illegal committed move")
            games.advance(game, state, seat, move)
            history = game.workspace_moves(state, seat)
            before = obs["history"]
            require(history[:len(before)] == before, "public history drift")
            feedback = history[len(before):]
            public_only(feedback)
            settled = ws.send("settle", feedback)
            require(new_feedback(name, feedback) == settled["y"] and settled["turn"] == turn,
                    "event alignment error")
            # Preserve the scorer field locally only *after* commitment and separate from model inputs.
            q = state.history[-1].get("q_truth") if name == "rhs" else None
            entry = dict(**result, review=review, attempts=attempts, public_feedback=feedback,
                         settled=settled, observation_sha256=sha(dump(obs)), offline_q=q)
            turns.append(entry)
            event(turn, result)
        raw = game.score(state)
        require(raw["primary_score"] is not None and not raw.get("parse_failed"), "missing score")
        require(name != "rhs" or len(turns) == 50, "RHS incomplete")
        if name == "hanabi" and raw["auxiliary_metrics"]["life_exhausted"]:
            require(raw["primary_score"] == 0, "life exhaustion must score zero")
        return dict(scenario=job.scenario, game=name, seat=seat, arm="base" if direct else "loop",
                    opening=task.opening_sha256, pair=task.pair_key, score=raw["primary_score"],
                    termination=raw["termination_reason"], turns=turns, auxiliary=raw["auxiliary_metrics"])
