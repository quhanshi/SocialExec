"""Bounded workspace conversations. Only the trusted loop may start one."""
from socialrsi.workspace.policy_file import decode, FileError
from ..native import decision, dump, sha
from .plans import validate
from .versions import paired

GUIDE = """Control one seat. Maximize your final payoff using only public rules, your observations and this private workspace. Your policy is fallible. Choose whether its assumptions still fit the evidence. The handoff asks for a decision, not necessarily a change. Distinguish noisy replies from evidence that an assumption failed. Check pending goals and opportunities before choosing.
Return ONE JSON object. Final decision {"move":"run","auto":true,"basis":"brief reason"} executes the runnable proposal now. For any personal choice set move to the exact native action object instead. Required boolean auto separately delegates future actions when true. You can choose the current action yourself and still delegate. With authorization, the program recomputes from new evidence each turn. You regain control before acting after 8 program actions, 2 consecutive wrong directional program forecasts, failure, requested review or a plan signal. Unknown and tie forecasts break the streak. Optional use_policy=false suspends future advice while manual. You can re-enable it.
Include your own "prediction":{"probability":0.5,"basis":"short evidence"} for the stated binary event given your action when applicable, using your own probability. Optional note replaces private memory. If you intend a future action, include "plan":{"goal":"...","target":"...","basis":"...","trigger":{"field":"visible.path","equals":1},"cancel":"...","acceptable":[native moves],"deadline":2,"review_in":1}. Use your own values. A field test can use equals, not_equals, at_least or at_most. Text or unknown conditions require review at review_in (default next own opportunity). Deadline counts future own opportunities. Target may be an object with seat and card_index if the interface exposes slots. To retire a plan use cancel_plans or completed_plans with a list of prior plan IDs. Register an updated plan separately. Do not treat advice alone as a commitment.
Instead of a move, you may request a tool. {"tool":"Read","file":"rules.py","start_line":1,"end_line":60} reads a line range. Read-only files: rules.md, schema.json, example.json, tests.py. Only rules.py is editable. {"tool":"Edit","edits":[{"old_string":"unique fragment","new_string":"replacement"}]}, {"tool":"Write","content":"complete source"}, {"tool":"Revert"} validate on frozen tests, current and recent visible inputs, then install. The original conflict check stays fixed. Run tests using {"tool":"Run"}. Optional preview=true on an edit stages it until {"tool":"Install"} on the same turn. {"tool":"Compare","limit":12} compares the preview or previous file against the current version on the same past observations. Historical fit cannot reveal unplayed payoffs. Set shadow=true on a decision to compare the previous version on later observations, without letting it act. Never combine tools and moves. If available_tools is zero, choose an action now."""
CHECK = """Before submission check the factual conflict evidence against the proposed action using only the visible input. Confirm it or choose a different legal action. Return one JSON object {"move": <exact legal action object>, "basis":"brief reason","prediction":{"probability":0.5,"basis":"short evidence"}}. Estimate your own probability for the final choice when applicable. This review concerns only the current action. No tools or changes to plans or authorization."""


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


def guide(task, options, sources):
    text = SHADOW_GUIDE if options.shadow else GUIDE
    if options.comparison:
        from ..action_comparison import PROMPT, TOOLS, VALUE_GUIDE, SCENARIO_GUIDE
        text += "\n" + PROMPT + TOOLS
        if options.comparison != "compare_actions":
            text += " " + VALUE_GUIDE + SCENARIO_GUIDE
    if options.scope:
        text += SCOPE
    if sources:
        text += "\nOptional read-only runtime files (use Read with line ranges): " + ", ".join(sources) + "."
    return (text + "\n" + task +
            " Optional goal_test can specify a visible field condition for subsequent success "
            "through the observation following the deadline. Omit it if not directly observable. "
            "Report completed_plans when an alternative move fulfills a pending commitment.")


def observations(seat, obs, why, pending):
    turns = seat.turns
    view = obs["state"]
    info = dict(view=view, note=seat.note, plans=pending, reasons=why,
                program_actions=seat.count, consecutive_misses=seat.misses,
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
    if seat.event:
        info["pending_forecasts"] = [t["turn"] for t in turns if t["forecast_status"]=="pending"]
        info["recent_resolutions"] = [dict(turn=t["turn"], result=t["actual"], status=t["forecast_status"])
                                      for t in turns if t["settled_at"]==seat.turn-1]
    if seat.ws.shadow:
        info["subsequent_version_comparison"] = paired(
            [(t["program_p"],t["previous_p"],t["actual"]) for t in seat.window])
        if seat.options.shadow:
            info["shadow_role"] = "pending preview" if seat.ws.tracking_preview else "previous version"
            if seat.ws.tracking_preview:
                info["pending_version"] = seat.ws.pending.version
    if seat.plans.resolved:
        info["observed_plan_outcomes"] = seat.plans.resolved
    return info


def _retirements(obj, active):
    for key in ("cancel_plans", "completed_plans"):
        ids = obj.get(key, [])
        if not isinstance(ids, list) or any(type(v) is not int or v not in active for v in ids):
            raise FileError("Retire active plan IDs only.")
    if set(obj.get("cancel_plans", [])) & set(obj.get("completed_plans", [])):
        raise FileError("Cannot cancel and complete the same plan.")


class _Session:
    def __init__(self, seat, obs):
        self.seat = seat
        self.obs = obs
        self.attempts = seat.attempts
        self.turn = seat.turn

    def decode_reply(self, raw, *, last):
        obj = decode(raw)
        if last:
            nested = recover_envelope(obj, self.seat.game, self.obs["state"])
            if nested is not obj:
                self.attempts[-1]["recovered_envelope"] = True
                return nested
        return obj


class Decision(_Session):
    """Tool receipts extend this session without re-entering the decision loop."""
    kind = "decision"
    limit = 4

    def __init__(self, seat, base, initial, obs, proposal, data):
        super().__init__(seat, obs)
        self.base = base
        self.initial = initial
        self.proposal = proposal
        self.enabled = seat.enabled
        self.data = data
        self.receipts = []
        self.error = None

    def render(self):
        payload = dict(self.data, program=self.proposal, version=self.seat.ws.file.version,
                       enabled=self.enabled, operations=self.receipts, issue=self.error,
                       available_tools=self.limit - len(self.attempts) - 1)
        return self.seat.render(self.seat.rule, payload)

    def _operation(self, obj):
        seat = self.seat
        attempt = self.attempts[-1]
        attempt["tool"] = str(obj["tool"])[:25]
        try:
            receipt = seat.ws.tool(obj, self.base, self.initial, self.obs, seat.turns)
        except (ValueError, TypeError, SyntaxError, KeyError, RecursionError) as exc:
            receipt = dict(error=str(exc)[-280:], unchanged=True)
        if seat.options.shadow and (receipt.get("changed") or receipt.get("preview")):
            for field in ("subsequent_version_comparison", "pending_version", "shadow_role", "action_comparison"):
                self.data.pop(field, None)
        if receipt.get("changed"):
            self.enabled = True
            seat.window.clear()
            self.proposal = seat.proposal(self.base, self.initial, self.obs, enabled=True)
        attempt.update(result=sha(dump(receipt)), changed=bool(receipt.get("changed")), failed="error" in receipt)
        self.receipts.append(receipt)

    def accept(self, raw):
        last = len(self.attempts) == self.limit
        try:
            obj = self.decode_reply(raw, last=last)
            self.error = None
            if "tool" in obj:
                if last or "move" in obj:
                    raise FileError("Final move needed. Do not mix tool and action.")
                self._operation(obj)
                return False
            move, run = resolve(obj, self.proposal, self.seat.game, self.obs["state"], self.enabled)
            ws = self.seat.ws
            if self.seat.options.shadow and "shadow" in obj:
                if type(obj["shadow"]) is not bool:
                    raise FileError("shadow must be boolean")
                if obj["shadow"] and ws.preview is None and ws.previous(self.base) is None:
                    raise FileError("No alternate exists. Stage an Edit with preview=true or omit shadow.")
            validate(obj.get("plan"))
            _retirements(obj, self.seat.plans.active)
            self.result = move, run, obj, self.proposal
            return True
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            self.error = str(exc)[-240:] + " Return a legal final move with boolean auto."
            self.attempts[-1]["invalid"] = self.error
            if last:
                raise ValueError(f"no valid decision at {self.turn}: {self.error}") from exc
            return False


class Review(_Session):
    """A conflict can change only the move and its associated prediction."""
    kind = "guard"

    def __init__(self, seat, obs, draft, evidence, proposal, plans, note):
        super().__init__(seat, obs)
        self.limit = 5 - len(self.attempts)
        self.data = dict(view=obs["state"], draft=draft, conflict=evidence,
                         program=proposal, plans=plans, note=note)
        if "round_history" not in obs["state"]:
            self.data["history"] = obs["history"]

    def render(self):
        return self.seat.render(CHECK + "\n" + self.seat.task, self.data)

    def accept(self, raw):
        last = len(self.attempts) == 5
        try:
            obj = self.decode_reply(raw, last=last)
            if "tool" not in obj and decision.legal(self.seat.game, self.obs["state"], obj.get("move")):
                self.result = obj
                return True
        except (ValueError, TypeError, RecursionError):
            pass
        if last:
            raise ValueError("no valid review")
        self.data["issue"] = "You must choose a legal native action object."
        return False
