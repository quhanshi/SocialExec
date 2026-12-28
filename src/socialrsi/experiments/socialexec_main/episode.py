"""Run or replay one native episode. Only the adapter sees the underlying state."""
from contextlib import ExitStack
from .native import AFTER_MOVE, check_submission, games, opening, decision, dump, prompt, require, sha
from .policy import Policy
from .runtime.loop import Pending


def run(row, files=None, agent=None, *, trace=None, audit=False, progress=None, timing=True):
    name, seat = row["benchmark"], row["evaluated_seat"]
    turns = []
    with ExitStack() as stack:
        if agent:
            stack.callback(agent.close)
        env, state = stack.enter_context(opening(row))
        policy = None
        if files is not None and trace is None:
            policy = stack.enter_context(Policy(name, files, harness=getattr(agent, "harness", None),
                after_move=getattr(agent, "after_move", AFTER_MOVE[name] if timing else True)))
        while not env.is_terminal(state):
            t = len(turns)+1
            require(t <= 100 and env.current_actor(state) == seat, "unexpected turn")
            obs = prompt.observation(env, state, seat, t)
            if t == 1:
                initial = obs["state"]
            pending = None
            if trace is not None:
                saved = trace["turns"][t-1]
                move, info = saved["move"], {}
                require(saved["turn"] == t and saved["visible_sha"] == sha(dump(obs)), "replay observation")
            elif agent is None:
                advice = policy.propose(initial, obs)
                move, info = advice["move"], dict(proposal=advice)
                if audit:
                    # Observation only. The frozen-program control always plays its own choice.
                    info["conflict"] = policy.check(obs["state"], move)
            else:
                choice = agent.decide(obs, initial, policy, turns)
                if isinstance(choice, Pending):
                    pending = choice
                    move, info = pending.move, {}
                else:
                    move, info = choice
            require(decision.legal(name, obs["state"], move), "illegal committed action")
            games.advance(env, state, seat, move)
            after = env.workspace_moves(state, seat)
            past = obs["history"]
            require(after[:len(past)] == past, "non-monotone feedback")
            feedback = after[len(past):]
            prompt.public_only(feedback)
            check_submission(name, seat, move, feedback)
            event = getattr(agent,"event",None)
            step = dict(turn=t, move=move, visible_sha=sha(dump(obs)), feedback=feedback,
                        actual=None if event else decision.new_feedback(name, feedback), **info)
            if trace is not None:
                require(step["actual"] == saved["actual"] and feedback == saved["feedback"], "replay feedback")
            if pending is not None:
                step = agent.settle(pending, step, terminal=env.is_terminal(state))
            elif agent:
                agent.settle(step)
            turns.append(step)
            if progress:
                progress(step)
        result = env.score(state)
        require(not result.get("parse_failed") and result["primary_score"] is not None, "no final score")
        require(name != "rhs" or len(turns) == 50, "incomplete simultaneous game")
        require(name != "hanabi" or not result["auxiliary_metrics"]["life_exhausted"]
                or result["primary_score"] == 0, "terminal rule")
        record = dict(pair=row["pair_key"], opening=row["opening_sha256"], turns=turns,
                      initial=sha(dump(files)) if files else None, score=result["primary_score"],
                      termination=result["termination_reason"])
        if trace is not None:
            require(all(record[k] == trace[k] for k in ("score","pair","opening","termination"))
                    and len(turns) == len(trace["turns"]), "replay result mismatch")
        return record
