"""One seat's trusted decision loop. The environment alone submits the sealed move."""
from copy import deepcopy
from dataclasses import dataclass
import json

from ..native import decision, dump, sha
from ..policy import PolicyFailure
from . import feedback
from .sessions import Decision, Review, forecast, guide, observations


@dataclass(frozen=True, slots=True)
class Pending:
    """An immutable decision. The receipt can add outcomes, never overwrite forecasts."""
    turn: int
    visible_sha: str
    _sealed: str

    @property
    def move(self):
        return json.loads(self._sealed)["move"]

    @property
    def info(self):
        return json.loads(self._sealed)["info"]


class Loop:
    def __init__(self, ws, guard, *, options, task, event, make_plans, render):
        self.game, self.options, self.harness = ws.game, options, ws.harness
        self.ws, self.guard = ws, guard
        self.task, self.render = task, render
        self.rule = guide(task, options, [name for name in ws.docs if name.startswith("runtime/")])
        self.event, self.after_move = event, ws.after_move
        self.make_plans, self.plans = make_plans, None
        self.enabled, self.auto = True, False
        self.count = self.misses = self.turn = 0
        self.note = ""
        self.window = []
        self._pending = None
        self._ended = False

    def close(self):
        self._ended = True
        try:
            self.guard.close()
        finally:
            self.ws.close()

    def proposal(self, policy, initial, obs, *, enabled):
        if not enabled:
            return dict(status="disabled", move=None, p=None)
        try:
            info = self.ws.active(policy).propose(initial, obs)
            return dict(info, status="review" if info["review"] else "ready")
        except PolicyFailure as exc:
            return dict(status="invalid", move=None, p=None, issue=str(exc)[-150:])

    def _disagreement(self, policy, initial, obs, proposal):
        """A preview may request a review but can never submit its own move."""
        if (not self.options.review_disagreement or not self.ws.tracking_preview
                or proposal["status"] != "ready"):
            return None
        try:
            other = self.ws.observer(policy).propose(initial, obs)
        except PolicyFailure:
            return None
        if other["review"] or other["move"] == proposal["move"]:
            return None
        return dict(active=proposal["move"], preview=other["move"], preview_p=other["p"],
                    preview_fallback=other["fallback"], conditional_on_own_move=self.after_move,
                    instruction="Compare the immediate and later consequences using visible evidence. "
                    "Choose the current move separately from installing a version and delegating future moves. "
                    "You may use the preview move once by giving its exact action without Install. "
                    "Forecast accuracy alone does not establish the value of an unplayed action.")

    def _reasons(self, turn, proposal, due):
        why = []
        if turn == 1:
            why.append("start")
        elif not self.auto:
            why.append("manual")
        else:
            if self.count >= 8:
                why.append("periodic")
            if self.misses >= 2:
                why.append("forecast")
            if proposal["status"] != "ready":
                why.append(proposal["status"])
        if due:
            why.append("plan")
        return why

    def _choose_observer(self, policy, obj):
        if self.options.shadow:
            old = self.ws.observer(policy) if self.ws.shadow else None
            self.ws.choose_shadow(policy, obj.get("shadow"))
            if not self.ws.shadow or self.ws.observer(policy) is not old:
                self.window.clear()
        elif type(obj.get("shadow")) is bool:
            self.ws.shadow = obj["shadow"] and self.ws.previous(policy) is not None

    def _review(self, obs, draft, proposal, plans, note):
        if not decision.legal(self.game, obs["state"], draft):
            raise PolicyFailure("illegal draft")
        try:
            evidence = self.guard.check(obs["state"], draft)
        except PolicyFailure:
            evidence = "The check could not run. Evidence unavailable. Review the move yourself."
        if not evidence:
            return evidence, {}
        review = Review(self, obs, draft, evidence, proposal, plans, note)
        return evidence, self.harness.invoke(review)

    def _forecasts(self, base, initial, obs, move, proposal):
        def predict(program):
            try:
                return program.forecast(initial, obs, move)
            except PolicyFailure:
                return None

        current = None
        if proposal["status"] in ("ready", "review"):
            current = proposal["p"] if move == proposal["move"] else predict(self.ws.active(base))
        other = predict(self.ws.observer(base)) if self.ws.shadow else None
        return current, other

    def decide(self, obs, initial, policy, turns):
        if self._ended or self._pending is not None or self.turn != len(turns):
            raise RuntimeError("Unexpected decision: closed seat or missing receipt")
        self.turns, self.turn, self.attempts = turns, len(turns) + 1, []
        if self.plans is None:
            self.plans = self.make_plans(initial["seat"])
        self._obs = deepcopy(obs)
        before = self.ws.file.version
        proposal = self.proposal(policy, initial, obs, enabled=self.enabled)
        original = proposal["move"]
        plans, due = self.plans.check(self.turn, obs["state"])
        why = self._reasons(self.turn, proposal, due)
        comparison = self._disagreement(policy, initial, obs, proposal)
        if comparison:
            why.append("disagreement")

        auto, enabled, note = self.auto, self.enabled, self.note
        if why:
            data = observations(self, obs, why, plans)
            if comparison:
                data["action_comparison"] = comparison
            session = Decision(self, policy, initial, obs, proposal, data)
            draft, run, obj, proposal = self.harness.invoke(session)
            auto = obj["auto"]
            enabled = auto or obj.get("use_policy", session.enabled)
            if isinstance(obj.get("note"), str):
                note = obj["note"][:650]
            self._choose_observer(policy, obj)
        else:
            draft, run, obj = proposal["move"], True, {}
        if not self.ws.tracking_preview:
            self.ws.discard_preview()

        evidence, reviewed = self._review(obs, draft, proposal, plans, note)
        move = reviewed.get("move", draft)
        if move != draft:
            run = False
        pred = forecast(reviewed) or (forecast(obj) if move == draft else None)
        program_p, other_p = self._forecasts(policy, initial, obs, move, proposal)
        info = dict(
            version_before=before, version=self.ws.file.version, initial_suggestion=original,
            proposal=proposal, reasons=why, program=run, auto=auto, enabled_next=enabled,
            program_p=program_p, previous_p=other_p, prediction=pred, shadow=self.ws.shadow,
            plan=obj.get("plan"), due=due, cancel_plans=obj.get("cancel_plans", []),
            completed_plans=obj.get("completed_plans", []), note=note, draft=draft,
            conflict=evidence, review_basis=str(reviewed.get("basis", ""))[:240],
            basis=str(obj.get("basis", "delegated"))[:240], attempts=self.attempts, requests=len(self.attempts))
        if comparison:
            info["action_comparison"] = comparison
        if self.options.shadow:
            info.update(observing_preview=self.ws.tracking_preview,
                        observed_version=self.ws.observer(policy).version if self.ws.shadow else None)
        self._pending = Pending(self.turn, sha(dump(self._obs)), dump(dict(move=move, info=info)))
        return self._pending

    def settle(self, pending, receipt, *, terminal=False):
        """Consume exactly one matching public receipt before allowing another decision."""
        if self._ended or pending is None or pending is not self._pending:
            raise RuntimeError("Unknown or already settled decision")
        if (set(receipt) != {"turn", "visible_sha", "move", "feedback", "actual"}
                or type(receipt["turn"]) is not int or receipt["turn"] != pending.turn
                or receipt["visible_sha"] != pending.visible_sha
                or dump(receipt["move"]) != dump(pending.move)):
            raise ValueError("Receipt does not match the pending decision")
        step = dict(receipt, **pending.info)
        if step["version"] != self.ws.file.version:
            raise RuntimeError("Program changed while awaiting a receipt")

        reset = bool(step["reasons"]) or step["move"] != step["draft"]
        # Failure after submission must stop the seat; the environment cannot submit twice.
        self._pending = None
        self._ended = True
        if self.event:
            misses = feedback.update(self.event, self.turns, step, terminal=terminal)
        else:
            step["miss"] = feedback.miss(step)
            misses = (0 if reset else self.misses) + 1 if step["miss"] else 0
        self.plans.advance(step)
        self.auto, self.enabled, self.note = step["auto"], step["enabled_next"], step["note"]
        self.count = (0 if reset else self.count) + int(step["program"])
        self.misses = misses
        if step["shadow"]:
            self.window.append(step)
        self.ws.observations.append(self._obs)
        self._obs = None
        step.update(consecutive=self.misses, count=self.count)
        if terminal:
            self.plans.terminal(step)
        self._ended = terminal
        return step
