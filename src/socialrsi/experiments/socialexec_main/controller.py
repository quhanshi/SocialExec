"""Conditional authorization for one seat in one episode. No benchmark policy lives here."""
from functools import partial
from socialrsi.workspace.policy_file import decode, FileError
from socialrsi.experiments.socialexec_loop import gateway
from .author import messages
from .native import AFTER_MOVE, decision, dump, sha, update_references
from .plans import Plans, validate
from .policy import Policy, PolicyFailure
from .revision import Workspace, paired
from . import feedback

GUIDE = """Control one seat. Maximize your final payoff using only public rules, your observations and this private workspace. Your policy is fallible. Choose whether its assumptions still fit the evidence. The handoff asks for a decision, not necessarily a change. Distinguish noisy replies from evidence that an assumption failed. Check pending goals and opportunities before choosing.
Return ONE JSON object. Final decision {"move":"run","auto":true,"basis":"brief reason"} executes the runnable proposal now. For any personal choice set move to the exact native action object instead. Required boolean auto separately delegates future actions when true. You can choose the current action yourself and still delegate. With authorization, the program recomputes from new evidence each turn. You regain control before acting after 8 program actions, 2 consecutive wrong directional program forecasts, failure, requested review or a plan signal. Unknown and tie forecasts break the streak. Optional use_policy=false suspends future advice while manual. You can re-enable it.
Include your own "prediction":{"probability":0.5,"basis":"short evidence"} for the stated binary event given your action when applicable, using your own probability. Optional note replaces private memory. If you intend a future action, include "plan":{"goal":"...","target":"...","basis":"...","trigger":{"field":"visible.path","equals":1},"cancel":"...","acceptable":[native moves],"deadline":2,"review_in":1}. Use your own values. A field test can use equals, not_equals, at_least or at_most. Text or unknown conditions require review at review_in (default next own opportunity). Deadline counts future own opportunities. Target may be an object with seat and card_index if the interface exposes slots. To retire a plan use cancel_plans or completed_plans with a list of prior plan IDs. Register an updated plan separately. Do not treat advice alone as a commitment.
Instead of a move, you may request a tool. {"tool":"Read","file":"rules.py","start_line":1,"end_line":60} reads a line range. Read-only files: rules.md, schema.json, example.json, tests.py. Only rules.py is editable. {"tool":"Edit","edits":[{"old_string":"unique fragment","new_string":"replacement"}]}, {"tool":"Write","content":"complete source"}, {"tool":"Revert"} validate on frozen tests, current and recent visible inputs, then install. The original conflict check stays fixed. Run tests using {"tool":"Run"}. Optional preview=true on an edit stages it until {"tool":"Install"} on the same turn. {"tool":"Compare","limit":12} compares the preview or previous file against the current version on the same past observations. Historical fit cannot reveal unplayed payoffs. Set shadow=true on a decision to compare the previous version on later observations, without letting it act. Never combine tools and moves. If available_tools is zero, choose an action now."""
CHECK = """Before submission check the factual conflict evidence against the proposed action using only the visible input. Confirm it or choose a different legal action. Return one JSON object {"move": <exact legal action object>, "basis":"brief reason","prediction":{"probability":0.5,"basis":"short evidence"}}. Estimate your own probability for the final choice when applicable. This review concerns only the current action. No tools or changes to plans or authorization."""


INTENT = """
On every final choice, including "run", explicitly include the plan field. Use null if you have no new commitment. Before submitting, check whether the value of your choice depends on YOU taking a particular action later. If you intend that follow-up, register it as a conditional plan now, with its target, basis, trigger, cancellation condition, acceptable moves and deadline. A private note cannot schedule a review. If a condition cannot be represented by a field comparison, describe it in words and set review_in. Do not invent commitments or re-register a pending plan just to fill the field."""


SCOPE = """
Distinguish an exception for the current choice from a reason to take over subsequent decisions. If your objection applies to this choice alone and the program can handle later observations, you may choose the action yourself and immediately authorize future recomputation with auto=true. When retaining manual control, state in your note what still requires it and what evidence would allow delegation again. Reassess that reason at each later opportunity. Advice may remain available while you choose manually."""


CAUSE = (" A prediction miss may reflect random variation, a response to your own actions, "
         "a change in the other player's behavior, or a mistaken assumption or implementation "
         "in your program. Distinguish these explanations using only available evidence. "
         "If uncertain, you can keep your current judgment and wait for distinguishing feedback.")

SHADOW_GUIDE = GUIDE.replace('on the same turn. {"tool":"Compare"', 'when you decide to activate it. {"tool":"Compare"').replace(
    "Set shadow=true on a decision to compare the previous version on later observations, without letting it act.",
    'If uncertain, you may keep the active file and test a competing hypothesis. Stage an Edit with preview=true '
    'and include "shadow":true in your final decision to keep the preview running only as a forecaster. '
    'It cannot act. At later reviews compare forecasts for the same new outcomes. Use {"tool":"Install"} '
    'only to activate it. Omit shadow to keep observing, or set it false to discard the preview. '
    'Without a preview, shadow=true compares a previously installed version if available.') + CAUSE


def forecast(obj):
    p = obj.get("prediction")
    if isinstance(p, dict) and decision.probability(p.get("probability")):
        return dict(probability=p["probability"], basis=str(p.get("basis", ""))[:200])
    return None


def recover_envelope(obj, game, view):
    """On the final attempt, accept a verbatim legal action alongside response metadata."""
    if not isinstance(obj, dict) or "move" in obj or "tool" in obj:
        return obj
    metadata = {"basis", "auto", "use_policy", "prediction", "note", "plan",
                "cancel_plans", "completed_plans", "shadow"}
    action = {k:v for k,v in obj.items() if k not in metadata}
    if not action or not decision.legal(game, view, action):
        return obj
    return dict({k:v for k,v in obj.items() if k in metadata}, move=action)


def resolve(obj, proposal, game, view, active):
    if type(obj.get("auto")) is not bool:
        raise FileError("A final move needs boolean auto.")
    if "use_policy" in obj and type(obj["use_policy"]) is not bool:
        raise FileError("use_policy is boolean.")
    if obj["auto"] and (not obj.get("use_policy", True) or proposal["status"] == "invalid"):
        raise FileError("Choose manually with auto=false or repair the program.")
    run = obj.get("move") == "run"
    if run and (not active or proposal["status"] != "ready"):
        raise FileError("Proposal unavailable or requesting review. Choose a native action.")
    move = proposal["move"] if run else obj.get("move")
    if not decision.legal(game, view, move):
        raise FileError(decision.MOVE[game])
    return move, run


class SocialExec:
    def __init__(self, game, files, docs, ask, mode="full", *, event: feedback.ForecastEvent | None = None,
                 review_disagreement=False):
        if review_disagreement and mode != "shadow":
            raise ValueError("Disagreement review requires shadow mode.")
        self.review_disagreement = review_disagreement
        self.game, self.ask, self.mode = game, ask, mode
        self.event = event
        self.after_move = event.after_move if event else AFTER_MOVE[game] or mode == "main"
        self.ws = Workspace(game, files, docs, after_move=self.after_move,
                            comparison=mode if mode in ("branches","expected_value") else "compare_actions")
        self.guard = Policy(game, files)
        self.enabled, self.auto = True, False
        self.count = self.misses = 0
        self.plans, self.note = None, ""
        description = event.description if event else decision.EVENTS[game]
        self.task = docs["rules.md"]+"\n"+decision.MOVE[game]+"\nForecast event: "+description
        if event:
            self.task += f". Feedback can take up to {event.horizon} own decision intervals."
        if not self.after_move:
            self.task += ". This event is simultaneous. forecast(c, move) receives move=None. Only previously observed actions belong to history."
        guide = SHADOW_GUIDE if mode=="shadow" else GUIDE
        if mode in ("compare_actions","branches","expected_value"):
            from .action_comparison import PROMPT, TOOLS, VALUE_GUIDE, SCENARIO_GUIDE
            guide += "\n" + PROMPT + TOOLS
            if mode!="compare_actions":
                guide += " " + VALUE_GUIDE + SCENARIO_GUIDE
        self.rule = guide + {"intent": INTENT, "scope": SCOPE}.get(mode, "") + "\n" + self.task
        if mode != "main":
            self.rule += (" Optional goal_test can specify a visible field condition for subsequent success "
                          "through the observation following the deadline. Omit it if not directly observable. "
                          "Report completed_plans when an alternative move fulfills a pending commitment.")
        self.window = []

    def close(self):
        self.guard.close()
        self.ws.close()

    def proposal(self, policy, initial, obs):
        if not self.enabled:
            return dict(status="disabled", move=None, p=None)
        try:
            info = self.ws.active(policy).propose(initial, obs)
            return dict(info, status="review" if info["review"] else "ready")
        except PolicyFailure as exc:
            return dict(status="invalid", move=None, p=None, issue=str(exc)[-150:])

    def compare_actions(self, policy, initial, obs, proposal):
        """A preview may request a review but can never submit its own move."""
        if (not self.review_disagreement or self.mode != "shadow" or not self.ws.tracking_preview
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

    def reasons(self, turn, proposal, due):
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

    def observations(self, obs, turns, why, pending):
        view = obs["state"]
        info = dict(view=view, note=self.note, plans=pending, reasons=why,
                    program_actions=self.count, consecutive_misses=self.misses,
                    recent=[{k:t.get(k) for k in ("turn","move","actual","program_p","prediction","basis","plan_results")}
                            for t in turns[-5:]])
        if "round_history" not in view:
            info["history"] = obs["history"]
        for source in ("program_p", "prediction"):
            pairs = []
            for step in turns:
                p = step.get(source)
                if isinstance(p, dict):
                    p = p["probability"]
                if step["actual"] is not None and p is not None:
                    pairs.append(dict(k=step["turn"], p1=p, actual=step["actual"]))
            summary = decision.errors(pairs)
            summary["differences"] = summary["differences"][-6:]
            info[source+"_errors"] = summary
        if self.event:
            info["pending_forecasts"] = [t["turn"] for t in turns if t["forecast_status"]=="pending"]
            info["recent_resolutions"] = [dict(turn=t["turn"], result=t["actual"], status=t["forecast_status"])
                                          for t in turns if t["settled_at"]==self.turn-1]
        if self.ws.shadow:
            info["subsequent_version_comparison"] = paired(
                [(t["program_p"],t["previous_p"],t["actual"]) for t in self.window])
            if self.mode=="shadow":
                info["shadow_role"] = "pending preview" if self.ws.tracking_preview else "previous version"
                if self.ws.tracking_preview:
                    info["pending_version"] = self.ws.pending.version
        if self.plans.resolved:
            info["observed_plan_outcomes"] = self.plans.resolved
        return info

    def _ask(self, system, payload):
        msg = messages(system, payload)
        try:
            gateway.wire(msg, 3, byte_limit=48000)
        except RuntimeError:
            payload = {**payload, "operations": payload.get("operations", [])[-1:], "recent":[]}
            msg = messages(system, payload)
            gateway.wire(msg, 3, byte_limit=48000)
        result = self.ask(self.turn, len(self.attempts), msg)
        self.attempts.append(dict(kind="decision" if system == self.rule else "guard",
                                  prompt=sha(dump(msg)), reply=sha(result)))
        return decode(result)

    def consult(self, base, initial, obs, proposal, data):
        receipts, error = [], None
        for i in range(4):
            try:
                obj = self._ask(self.rule, dict(data, program=proposal, version=self.ws.file.version,
                           enabled=self.enabled, operations=receipts, issue=error, available_tools=3-i))
                error = None
                if "tool" in obj:
                    if i == 3 or "move" in obj:
                        raise FileError("Final move needed. Do not mix tool and action.")
                    self.attempts[-1]["tool"] = str(obj.get("tool"))[:25]
                    try:
                        if obj["tool"]=="CompareActions" and self.mode not in ("compare_actions","branches","expected_value"):
                            raise FileError("Action comparison is not enabled in this mode.")
                        receipt = self.ws.tool(obj, base, initial, obs, self.turns)
                        if self.mode=="shadow" and (receipt.get("changed") or receipt.get("preview")):
                            for field in ("subsequent_version_comparison","pending_version","shadow_role",
                                          "action_comparison"):
                                data.pop(field,None)
                        if receipt.get("changed"):
                            self.enabled = True
                            self.window.clear()
                            proposal = self.proposal(base, initial, obs)
                    except (ValueError, TypeError, SyntaxError, RuntimeError, KeyError, RecursionError) as exc:
                        receipt = dict(error=str(exc)[-280:], unchanged=True)
                    self.attempts[-1].update(result=sha(dump(receipt)), changed=bool(receipt.get("changed")),
                                             failed="error" in receipt)
                    receipts.append(receipt)
                    continue
                if i == 3:
                    nested = recover_envelope(obj, self.game, obs["state"])
                    if nested is not obj:
                        self.attempts[-1]["recovered_envelope"] = True
                        obj = nested
                move, run = resolve(obj, proposal, self.game, obs["state"], self.enabled)
                if self.mode=="shadow" and "shadow" in obj:
                    if type(obj["shadow"]) is not bool:
                        raise FileError("shadow must be boolean")
                    if obj["shadow"] and self.ws.preview is None and self.ws.previous(base) is None:
                        raise FileError("No alternate exists. Stage an Edit with preview=true or omit shadow.")
                if self.mode == "intent" and "plan" not in obj:
                    raise FileError("Include a plan or explicitly use plan=null if no new commitment.")
                validate(obj.get("plan"))
                for k in ("cancel_plans", "completed_plans"):
                    if not isinstance(obj.get(k, []), list) or any(type(v) is not int or v not in self.plans.active
                                                               for v in obj.get(k, [])):
                        raise FileError("Retire active plan IDs only.")
                if set(obj.get("cancel_plans", [])) & set(obj.get("completed_plans", [])):
                    raise FileError("Cannot cancel and complete the same plan.")
                return move, run, obj, proposal
            except (ValueError, TypeError, KeyError, RecursionError) as exc:
                error = str(exc)[-240:] + " Return a legal final move with boolean auto."
                self.attempts[-1]["invalid"] = error
        raise ValueError(f"no valid decision at {self.turn}: {error}")

    def review(self, draft, evidence, obs, proposal, pending):
        data = dict(view=obs["state"], draft=draft, conflict=evidence,
                    program=proposal, plans=pending, note=self.note)
        if "round_history" not in obs["state"]:
            data["history"] = obs["history"]
        while len(self.attempts) < 5:
            try:
                obj = self._ask(CHECK+"\n"+self.task, data)
                if len(self.attempts) == 5:
                    nested = recover_envelope(obj, self.game, obs["state"])
                    if nested is not obj:
                        self.attempts[-1]["recovered_envelope"] = True
                        obj = nested
                if "tool" not in obj and decision.legal(self.game, obs["state"], obj.get("move")):
                    return obj
            except (ValueError, TypeError, RecursionError):
                pass
            data["issue"] = "You must choose a legal native action object."
        raise ValueError("no valid review")

    def decide(self, obs, initial, policy, turns):
        self.turns, self.turn, self.attempts = turns, len(turns)+1, []
        if self.plans is None:
            self.plans = Plans(partial(update_references, self.game, initial["seat"]), legacy=self.mode == "main")
        view = obs["state"]
        before = self.ws.file.version
        proposal = self.proposal(policy, initial, obs)
        original = proposal
        pending, due = self.plans.check(self.turn, view)
        why = self.reasons(self.turn, proposal, due)
        comparison = self.compare_actions(policy, initial, obs, proposal)
        if comparison:
            why.append("disagreement")
        if why:
            data = self.observations(obs, turns, why, pending)
            if comparison:
                data["action_comparison"] = comparison
            move, run, obj, proposal = self.consult(policy, initial, obs, proposal, data)
            self.count = self.misses = 0
            self.auto = obj["auto"]
            self.enabled = self.auto or obj.get("use_policy", self.enabled)
            if isinstance(obj.get("note"), str):
                self.note = obj["note"][:650]
            if self.mode=="shadow":
                observed = self.ws.observer(policy) if self.ws.shadow else None
                self.ws.choose_shadow(policy,obj.get("shadow"))
                if not self.ws.shadow or self.ws.observer(policy) is not observed:
                    self.window.clear()
            elif type(obj.get("shadow")) is bool:
                self.ws.shadow = obj["shadow"] and self.ws.previous(policy) is not None
        else:
            move, run, obj = proposal["move"], True, {}
        if not self.ws.tracking_preview:
            self.ws.discard_preview()
        pred, draft = forecast(obj), move
        try:
            evidence = self.guard.check(view, move)
        except PolicyFailure:
            evidence = "The check could not run. Evidence unavailable. Review the move yourself."
        reviewed = None
        if evidence:
            reviewed = self.review(move, evidence, obs, proposal, pending)
            move = reviewed["move"]
            if move != draft:
                self.count = self.misses = 0
                run, pred = False, None
            pred = forecast(reviewed) or pred
        program_p, other_p = None, None
        if proposal["status"] in ("ready","review"):
            try:
                program_p = proposal["p"] if move == proposal["move"] else self.ws.active(policy).forecast(initial, obs, move)
            except PolicyFailure:
                pass
        if self.ws.shadow:
            try:
                other_p = self.ws.observer(policy).forecast(initial, obs, move)
            except PolicyFailure:
                pass
        if run:
            self.count += 1
        self.ws.observations.append(obs)
        return move, dict(version_before=before, version=self.ws.file.version, initial_suggestion=original["move"],
            proposal=proposal, reasons=why, program=run, auto=self.auto, enabled_next=self.enabled,
            program_p=program_p, previous_p=other_p, prediction=pred, shadow=self.ws.shadow,
            plan=obj.get("plan"), due=due, cancel_plans=obj.get("cancel_plans",[]),
            completed_plans=obj.get("completed_plans",[]), note=self.note, draft=draft,
            conflict=evidence, review_basis=str((reviewed or {}).get("basis",""))[:240],
            basis=str(obj.get("basis","delegated"))[:240], attempts=self.attempts, requests=len(self.attempts),
            **(dict(action_comparison=comparison) if comparison else {}),
            **(dict(observing_preview=self.ws.tracking_preview,
                    observed_version=self.ws.observer(policy).version if self.ws.shadow else None)
               if self.mode=="shadow" else {}))

    def settle(self, step, *, terminal=False):
        self.plans.advance(step)
        if self.event:
            self.misses = feedback.update(self.event,self.turns,step,terminal=terminal)
        else:
            step["miss"] = feedback.miss(step)
            self.misses = self.misses + 1 if step["miss"] else 0
        if step["shadow"]:
            self.window.append(step)
        step.update(consecutive=self.misses, count=self.count)
