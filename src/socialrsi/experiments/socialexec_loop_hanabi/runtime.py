"""Versioned opt-in Hanabi workspace. V1 modules and historical replay signatures stay immutable."""
from contextlib import contextmanager
import json
from pathlib import Path
import threading

from socialrsi.workspace.hanabi_faces import RULE
from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.experiments.socialexec_study import games
from socialrsi.experiments.socialexec_study.decision import new_feedback, legal
from socialrsi.experiments.socialexec_loop import prompt, rollout, workspace
from socialrsi.experiments.socialexec_loop.plan import IMAGE, dump, sha, require

HERE = Path(__file__).resolve().parent
GUEST = ("cards.py", "public_play.py", "loop_events.py", "loop_seat.py")

RULES = f"""Two-player Hanabi. Maximize team score, up to 25. A third misfire scores zero.
Use a move in legal_moves. Slot 0 is oldest. {RULE}
Play/discard shifts slots and draws on the right. A hint costs one token, touches all matching cards,
and excludes that attribute on untouched slots. Discards or finishing a color replenish up to 8.
When the last card is drawn each player has one last turn. Protect irreplaceable cards.

Distinguish two questions:
1. stats.play_chance[i] estimates success if YOU play slot i, assuming uniform deals consistent with
public counts and clues. It ignores the partner's intentions. stats.certain and stats.impossible are
exact logical sets. Do not replace a hint or discard with a play excluded by the clues.
An impossible PLAY triggers review before submission. After a warning only, a deliberate sacrifice
requires the same manual move and "accept_loss":true. Otherwise omit accept_loss.
2. p forecasts the PARTNER choosing PLAY next, conditional on the exact action, not its success.
stats.replies maps P0/D0 (play/discard at slot 0), R1 (rank 1 clue), CR (red clue), etc. to
[chance their clues prove at least one play after your move, predicted p]. stats.observed lists
[observations,plays] with a proven play (sure) or without one (other, split into other_hint and
other_move). hint_weight is the current posterior weight for splitting the unproven group by hint
versus pooling. It is not a play probability. Clues include negatives.
Inspect the evidence when revising. A routine eight-turn review does not itself indicate an error.
"""


def checkout(task):
    """Overlay just the task-specific guest files. No changes to V1 sources or frozen action policy."""
    require(task.benchmark == "hanabi", "only Hanabi uses this overlay")
    files = workspace.checkout(task)
    files["parent_seat.py"] = files.pop("loop_seat.py")
    files["parent_events.py"] = files.pop("loop_events.py")
    for name in GUEST:
        require(name not in files, "workspace filename collision")
        files[name] = (HERE/"guest"/name).read_bytes().replace(b"\r\n", b"\n")
    return files


class Workspace(workspace.Workspace):
    def __init__(self, task, direct=False):
        self.active, self.previous = "", None
        self.name, self.direct = task.benchmark, direct
        self.session = python_session(IMAGE, threading.BoundedSemaphore(1), files=checkout(task))


def check_view(obs):
    """Fail closed even if a future adapter extends a nested card or action record."""
    prompt.public_only(obs)
    require(set(obs)=={"state","history"}, "view schema")
    s = obs["state"]
    require(set(s)==set(prompt.STATE["hanabi"].split()) | {"round","seat","people"}, "state schema")
    require(set(s["fireworks"])==set("RYGWB"), "color schema")
    for name in ("partner_hand","discard_pile"):
        require(all(set(card)=={"color","rank"} for card in s[name]), "card schema")
    for name in ("own_card_knowledge","partner_card_knowledge"):
        fields={"color","rank","plausible_colors","plausible_ranks"}
        require(all(set(k)==fields for k in s[name]), "clue schema")
    require(all(set(r)=={"id","player","move","misfire"} for r in obs["history"]), "history schema")
    shapes = {
        "PLAY":{"card_index"}, "DISCARD":{"card_index"},
        "REVEAL_COLOR":{"target_offset","color"}, "REVEAL_RANK":{"target_offset","rank"},
    }
    for m in [*s["legal_moves"], *(row["move"] for row in obs["history"])]:
        kind=m.get("action_type")
        require(kind in shapes and set(m)==shapes[kind] | {"action_type"}, "move schema")


def messages(obs, receipt, active, previous, error=None):
    check_view(obs)
    result = prompt.messages("hanabi", obs, receipt, active, previous, error)
    result[0]["content"] = RULES + "\n" + prompt.INSTRUCTION
    return result


@contextmanager
def opening(task):
    if task.split == "screen":
        with games.opening(task) as opened:
            yield opened
        return
    require(task.split == "offline_dev" and task.benchmark == "hanabi", "development games only")
    game = ADAPTERS["hanabi"]()
    state = game.initialize({**task.item_payload, **task.manifest_entry()}, seed=task.env_seed)
    try:
        require(state.deck_spec.split == "offline_dev" and
                state.deck_spec.opening_sha256() == task.opening_sha256 and
                game.evaluated_seat(state) == task.evaluated_seat, "offline opening mismatch")
        if not game.is_terminal(state) and game.current_actor(state) != task.evaluated_seat:
            game.advance_non_evaluated(state, None)
        yield game,state
    finally:
        game.close_state(state)


def _decision(ws, review, obs, case, ask):
    attempts, issue = [], None
    turn = review["turn"]
    for trial in range(3):
        msgs = messages(obs,review,ws.active,ws.previous,issue)
        answer = ask(case,turn,trial,msgs)
        try:
            reply = json.loads(answer)
            if type(reply) is not dict or len(dump(reply).encode()) > 8000:
                raise ValueError("format")
        except (ValueError, TypeError, RecursionError):
            issue = "Return a concise JSON decision with move and auto."
            attempts.append(dict(issue=issue))
            continue
        result = ws.send("answer",reply)
        if result.get("rejected"):
            issue = result["rejected"]
            attempts.append(dict(issue=issue))
            continue
        ws.verify(result,reply)
        attempts.append(dict(reply=reply,prompt_sha256=sha(dump(msgs))))
        return result,attempts
    raise rollout.InvalidReview(f"{case} turn {turn}: no valid reply after three attempts")


def episode(job, ask=None, event=lambda *args: None, *, observe=None):
    """Same job/ask interface as V1. ask=None runs the frozen program, without model traffic.

    event receives committed results. For Hanabi audit, observe receives a detached seat view
    before any action. No environment object or hidden state is passed to either callback.
    Keep live callers in a separate, budgeted run. This module does not create a provider.
    """
    task = job.data
    if task.benchmark != "hanabi":
        return rollout.episode(job,ask,event)
    seat = task.evaluated_seat
    turns = []
    with opening(task) as (game,state), Workspace(task,ask is None) as ws:
        while not game.is_terminal(state):
            turn = len(turns) + 1
            require(turn <= 100 and game.current_actor(state)==seat, "not the focal turn")
            obs = prompt.observation(game,state,seat,turn)
            check_view(obs)
            if observe is not None:
                observe(json.loads(dump(obs)))
            result = ws.send("begin",obs)
            ws.verify(result)
            review, attempts = None, []
            if result["request"]:
                require(ask is not None, "unexpected review under direct policy")
                review = result
                result,attempts = _decision(ws,review,obs,job.scenario,ask)
            require(result["turn"]==turn and not result["request"] and
                    legal("hanabi",obs["state"],result["move"]), "invalid committed action")
            games.advance(game,state,seat,result["move"])
            history = game.workspace_moves(state,seat)
            size = len(obs["history"])
            require(history[:size] == obs["history"], "prefix drift")
            feedback = history[size:]
            prompt.public_only(feedback)
            settled = ws.send("settle",feedback)
            require(settled["turn"]==turn and settled["y"]==new_feedback("hanabi",feedback),
                    "public response mismatch")
            turns.append(dict(**result,review=review,attempts=attempts,settled=settled,
                              public_feedback=feedback,observation_sha256=sha(dump(obs))))
            event(turn,result)
        raw = game.score(state)
        require(raw["primary_score"] is not None and not raw.get("parse_failed"), "no terminal score")
        require(not raw["auxiliary_metrics"]["life_exhausted"] or raw["primary_score"]==0,
                "life exhaustion must score zero")
        return dict(scenario=job.scenario,game="hanabi",seat=seat,arm="base" if ask is None else "loop_hanabi_v2",
                    opening=task.opening_sha256,pair=task.pair_key,score=raw["primary_score"],
                    termination=raw["termination_reason"],turns=turns,auxiliary=raw["auxiliary_metrics"])
