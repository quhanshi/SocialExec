"""History + a model-owned commitment. No reference to a deal, branch, scorer or partner policy."""
from __future__ import annotations

from copy import deepcopy
import json

from socialrsi.experiments.socialexec_loop import prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require
from socialrsi.experiments.socialexec_skill import protocol as skill
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.workspace.hanabi_faces import to_faces

CONTROL = "Hf"
TREATMENT = "Plan"
ARMS = (CONTROL, TREATMENT)
FORMAT = """
Separate your reply from a Python function's return value. A normal decision is
{"move":"run","auto":true} or {"move":<one exact legal move object>,"auto":false}.
Only move, auto, optional note and the documented edit fields belong in that JSON.
NEVER put p or review at the top level. Those fields belong inside decide(x) only.
The existing rule is general and may be unaware of your particular intentions or conventions.
Your note is private memory for you. It is not an instruction executed by the program."""
GUIDE = """
You may store a conditional plan with your final decision. Use it when a future choice
depends on a signal or an opportunity you need to remember. Otherwise omit it.
Optional extra field "watch":{"goal":"...","when":"...","cancel":"...","within":2,
"options":["..."],"slot":0}. Give short strings, a horizon of 1 to 8 future turns,
and an optional current partner slot to track. Omit slot if irrelevant.
While a plan is active, you regain control each turn through the deadline even if auto=true.
Omitting watch keeps it through its deadline. Use "watch":null to close it or a new object to
replace it. Tests alone never change it. Consult your private commitment before authorizing a
move. Compare the latest evidence with your own trigger and cancellation conditions.
If the goal still applies, check that the proposed move actually implements it.
If the situation changed, reconsider the goal and alternatives. Never follow stale coordinates.
The tracker records original slots and observed events, without interpreting their meaning.
No progress field selects a move. Decide for yourself."""
FIELDS = {"goal", "when", "cancel", "options", "within", "slot"}


def valid_watch(value, size):
    return (
        isinstance(value, dict) and value.keys() <= FIELDS
        and all(isinstance(value.get(k), str) and 0 < len(value[k].strip()) <= 200
                for k in ("goal", "when", "cancel"))
        and type(value.get("within")) is int and 1 <= value["within"] <= 8
        and (value.get("slot") is None or type(value["slot"]) is int and 0 <= value["slot"] < size)
        and isinstance(value.get("options"), list) and len(value["options"]) <= 6
        and all(isinstance(a, str) and len(a) <= 100 for a in value["options"])
        and len(dump(value).encode()) <= 1200
    )


def remember(intent, obs, turn):
    """Keep identity by position at registration, including duplicate cards."""
    return dict(intent=deepcopy(intent), turn=turn, cursor=len(obs["history"]),
                hand=deepcopy(obs["state"]["partner_hand"]), seat=obs["state"]["seat"])


def progress(memory, obs):
    """Read only the actor's observation. Ranks are in HLE units until the final projection."""
    state, history = obs["state"], obs["history"]
    order = list(range(len(memory["hand"])))
    seen, events = set(), []
    for row in history[memory["cursor"]:]:
        m = row["move"]
        kind = m["action_type"]
        if row["player"] != memory["seat"] and kind in ("PLAY", "DISCARD"):
            pos = m["card_index"]
            original = order.pop(pos)
            order.append(None)
            events.append(dict(event=kind, current_at_event=pos, original=original, id=row["id"]))
        if row["player"] == memory["seat"] and kind in ("REVEAL_RANK", "REVEAL_COLOR"):
            attr = "color" if kind == "REVEAL_COLOR" else "rank"
            hits = [i for i in order if i is not None and memory["hand"][i][attr] == m[attr]]
            seen.update(hits)
            events.append(dict(event=kind, marked_original=hits, id=row["id"]))
    cards = []
    for i, card in enumerate(memory["hand"]):
        slot = order.index(i) if i in order else None
        if slot is not None:
            require(state["partner_hand"][slot] == card, "public card identity drift")
        cards.append(dict(original=i, current=slot, card=to_faces(card), marked_since=i in seen))
    return dict(intent=memory["intent"], original_slots=cards, events=events,
                turns_left_including_now=memory["turn"] + memory["intent"]["within"] - state["round"] + 1)


class Workspace(runtime.Workspace):
    """The method alone owns the plan. Never install an unaccepted or rejected update."""

    def __init__(self, task, arm, *, prior=None):
        require(task.benchmark == "hanabi" and arm in ARMS, "unexpected task or arm")
        super().__init__(task)
        self.arm, self.prior = arm, prior
        self.memory = self.view = None
        self.events = []

    def send(self, op, data):
        if op == "begin":
            self.view = data
            if self.prior is not None and data["state"]["round"] == 1:
                # Both executors inherit the same model-written note.
                note = self.prior["note"]
                require(self.run(f"seat.note={note!r}\nprint('true')") is True, "note not stored")
                if self.arm == TREATMENT and self.prior["watch"]:
                    self.memory = remember(self.prior["watch"], data, 0)
            out = super().send(op, data)
            require(self.memory is None or out["request"], "delegation bypassed a pending plan")
            if not out["request"]:
                self.events.append(dict(automatic=True))
            return out
        if op != "answer" or not isinstance(data, dict):
            return super().send(op, data)
        answer = dict(data)
        preview = answer.get("edit") == "test" or (answer.get("edit") == "install" and "code" in answer)
        if preview:
            return super().send(op, answer)
        extra = {}
        if "p" in answer:
            # p has no meaning on a top-level action. Keep the raw receipt for auditing.
            if type(answer["p"]) not in (int, float) or not 0 <= answer["p"] <= 1:
                return {"rejected": "omit top-level p; p belongs only in a function return"}
            extra["unused_p"] = answer.pop("p")
        current = self.memory
        t = self.view["state"]["round"]
        if current and t >= current["turn"] + current["intent"]["within"]:
            current = None
        if self.arm == TREATMENT and "watch" in answer:
            value = answer.pop("watch")
            if value is not None and not valid_watch(value, len(self.view["state"]["partner_hand"])):
                return {"rejected": "watch needs goal, when, cancel, within (1..8), options (strings), optional slot"}
            current = remember(value, self.view, t) if value else None
            extra["update"] = value
        requested = answer.get("auto")
        if current and requested is True:
            answer["auto"] = False  # interrupt before the next move, never change the chosen move
        out = super().send(op, answer)
        if out.get("request") is False:
            self.events.append(dict(automatic=False, checked=self.memory is not None,
                                    requested_auto=requested, scheduled=current is not None, **extra))
            self.memory = current
        return out

    def prepare(self, messages, rules=""):
        messages[0]["content"] += "\n" + FORMAT + ("\n" + rules if rules else "")
        if self.arm == TREATMENT:
            messages[0]["content"] += "\n" + GUIDE
            if self.memory:
                u = json.loads(messages[1]["content"])
                u["commitment"] = progress(self.memory, self.view)
                prompt.public_only(u)
                messages[1]["content"] = dump(u)
        require(not skill.BAD.search(messages[1]["content"]), "sensitive prompt")


def native(job, arm, ask):
    """Unmodified native H loop, including replay, tests, monitoring and rollback."""
    ws = Workspace(job.data, arm)

    def query(s, turn, trial, messages, eligible):
        ws.prepare(messages)
        return ask(arm + "/" + s, turn, trial, messages)

    try:
        result = runtime.episode(job, query, workspace_factory=lambda task: ws)
    except runtime.NoDecision as exc:
        result = dict(score=None, failure="no_decision", turn=exc.turn, attempts=exc.attempts)
    return dict(**result, audit=ws.events)
