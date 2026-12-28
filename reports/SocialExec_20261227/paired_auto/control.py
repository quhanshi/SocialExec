"""Original H authorization and watcher over the frozen, model-written five-file policies."""
import json
from pathlib import Path
import sys

from ..paired_native.controller import Controller, SYSTEM, clip, decode, FileError
from ..paired_native.native import sha, dump, require, decision, plan

# Import the same three trusted modules as the original guest. Generated rules stay in Docker.
GUEST = Path(plan.__file__).parent / "guest"
sys.path.insert(0, str(GUEST))
try:
    import loop_events, loop_watch, loop_evidence
finally:
    sys.path.pop(0)
for module in (loop_watch, loop_events, loop_evidence):
    require(Path(module.__file__).resolve().parent == GUEST.resolve(), "wrong H module")

INSTRUCTION = SYSTEM.replace(
    "You choose every move.", "You choose when to delegate and when to act yourself.").replace(
    'Final decision: {"move": <legal action object>, "basis": "brief reason"}. Always copy the actual action, even to follow the program.',
    'Final decision: {"move":"run","auto":true,"basis":"brief reason"} uses the current runnable advice now and delegates later turns. '
    'Alternatively set move to an exact legal action to play this turn yourself. Every final decision must include boolean auto. '
    'Only you authorize future execution. Set auto=false to remain in manual control, or true to delegate subsequent turns. '
    'While delegated you regain control before the next action after two consecutive wrong directional program forecasts, '
    'eight program actions, or if the policy requests review or fails. Missing outcomes and p=0.5 break the streak. '
    'handoff contains the reasons for asking you, the program forecast and the previous window. '
    'In rules.py you may define review(self, view, move) returning True to ask for manual review of that move.').replace(
    'Set "use_policy":false or true to stop or resume future automatic computation, never automatic moves.',
    'Optional use_policy=false disables future advice while manual. Set use_policy=true to restore it. Delegation requires enabled advice.')

# The model-written RHS policy has its own probabilistic predictor, unlike H's P03.
# Read the same helper in its original guest. No additional choice rule is supplied.
EXTRA = """
from types import SimpleNamespace
_agent = seat.Rules()
_review = getattr(_agent, 'review', None)
_flag = _review(_view, _move) if _review else False
_p = None
if 'round_history' in _view and hasattr(_agent,'_hist') and hasattr(_agent,'_p1'):
    _p = _agent._p1(_agent._hist(SimpleNamespace(view=_view))[0])
print(json.dumps([_flag,_p],allow_nan=False))
"""


def proposal(game, policy, obs, opening, has_hook):
    view = obs["state"]
    try:
        move = policy.compute(obs, opening)
        if not decision.legal(game, view, move):
            raise ValueError("policy returned an illegal action")
        review, p = False, None
        if game == "rhs" or has_hook:
            env = "_view,_move=json.loads("+repr(dump([view, move]))+")\n"
            out = policy.guest.run_code(env + EXTRA, timeout_s=9)
            if not out.get("ok") or out.get("truncated"):
                raise ValueError("invalid forecast or review hook")
            review, p = json.loads(out["stdout"])
            if type(review) is not bool:
                raise ValueError("review must return a boolean")
        if p is None:
            stats = loop_events.evidence(game, obs["history"], view["seat"])
            p = loop_events.probability(game, stats, move, {})
        if not decision.probability(p):
            raise ValueError("invalid probability")
        return dict(move=move, p=p, status="review" if review else "base")
    except (ValueError, TypeError, KeyError, ArithmeticError, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) and not str(exc).startswith("guest:"):
            raise
        return dict(move=None, p=None, status="invalid", error=type(exc).__name__)


def reasons(first, authorized, watch, active):
    if first:
        return ["start"]
    if not authorized:
        return ["manual"]
    out = watch.due()
    if active["status"] in ("review", "invalid"):
        out.append(active["status"])
    return out


def resolve(obj, active, game, view):
    if type(obj.get("auto")) is not bool:
        raise FileError("Include auto=true or auto=false in your final move.")
    if obj["auto"] and obj.get("use_policy") is False:
        raise FileError("Cannot delegate with use_policy=false.")
    if obj["auto"] and active["status"]=="invalid":
        raise FileError("Repair the invalid policy or choose a native move with auto=false.")
    program = obj.get("move") == "run"
    if program and active["status"] != "base":
        raise FileError("Program is unavailable or requests review. Choose a legal native move.")
    move = active["move"] if program else obj.get("move")
    if not decision.legal(game, view, move):
        raise FileError("Invalid move. "+decision.MOVE[game])
    return move, program


class Delegated(Controller):
    def __init__(self, *args):
        super().__init__(*args)
        self.watch = loop_watch.Watch(self.name)
        self.authorized = False

    def rule(self):
        return INSTRUCTION + "\n\n" + self.docs["rules.md"] + "\n" + decision.MOVE[self.name] + (
            ' The special string "run" is also allowed for a runnable policy.\nForecast event: '
            + decision.EVENTS[self.name] + ".")

    def inspect(self, turns, view):
        check = super().inspect(turns, view)
        check["handoff"] = self.handoff
        return check

    def settle(self, step):
        settled = self.watch.settle(step["feedback"])
        require(settled["y"] == step["actual"], "feedback mismatch")
        step["watch"] = settled

    def decide(self, obs, initial, policy, turns):
        turn, before = len(turns)+1, self.file.version

        def current():
            if not self.active:
                return dict(move=None, p=None, status="disabled")
            return proposal(self.name, self.modified or policy, obs, initial, "review" in self.file.source)

        active = current()
        initial_advice, first_status = active["move"], active["status"]
        why = reasons(turn == 1, self.authorized, self.watch, active)
        attempts, receipts = [], []
        pred, pending, issue = None, None, None
        obj = {"move":"run", "auto":True, "basis":"delegated"}
        if why:
            for i in range(5):
                self.handoff = dict(reasons=why, status=active["status"], program_p=active["p"],
                                    automatic=self.watch.automatic, streak=self.watch.streak)
                msg = self.messages(obs, turns, active["move"], issue, receipts, 5-i)
                raw = self.ask(self.key, turn, i, msg)
                log = dict(prompt=sha(dump(msg)), response=sha(raw))
                attempts.append(log)
                issue = None
                try:
                    obj = decode(raw)
                    if "tool" in obj:
                        if "move" in obj or len(receipts)>=3 or i==4:
                            raise FileError("Return a final move without tools.")
                        try:
                            result = self.run_tool(obj, initial, policy, obs)
                            if "suggestion" in result:
                                active = current()
                                require(result["suggestion"] == active["move"] or active["status"] == "invalid",
                                        "unstable candidate")
                        except (FileError,ValueError,SyntaxError,RuntimeError,KeyError,TypeError,RecursionError) as exc:
                            result = dict(unchanged=True, error=clip(str(exc), 300))
                        receipts.append(result)
                        log.update(tool=clip(str(obj.get("tool")),30), result=sha(dump(result)))
                        continue
                    move, program = resolve(obj, active, self.name, obs["state"])
                    break
                except (ValueError, TypeError, RecursionError) as exc:
                    issue = clip(str(exc), 200)+". Return JSON with move and boolean auto."
                    log["invalid"] = issue
            else:
                raise RuntimeError(f"{self.key} turn {turn} exhausted five replies")
            pred = obj.get("prediction")
            if isinstance(pred,dict) and decision.probability(pred.get("probability")):
                pred = dict(probability=pred["probability"], basis=clip(str(pred.get("basis","")),240))
            else:
                pred = None
            pending = obj.get("plan")
            if not (isinstance(pending,dict) and type(pending.get("deadline")) is int and 1<=pending["deadline"]<=100
                    and all(k in pending for k in ("goal","basis","trigger","acceptable"))
                    and isinstance(pending["acceptable"],list) and len(dump(pending).encode())<=1600):
                pending = None
            if isinstance(obj.get("cancel_plans"),list):
                self.retired.update(t for t in obj["cancel_plans"] if type(t) is int and 1<=t<turn)
            if isinstance(obj.get("note"),str):
                self.note = clip(obj["note"],650)
            if type(obj.get("use_policy")) is bool:
                self.active = obj["use_policy"]
            self.watch.start_window(before != self.file.version)
        else:
            move, program = resolve(obj, active, self.name, obs["state"])
            pred = dict(probability=active["p"], basis="program forecast before action")
        self.authorized = obj["auto"]
        if self.authorized:
            self.active = True
        self.watch.commit(turn, active, None, move, program)
        self.views.append((obs,active["move"]))
        return move, dict(suggestion=active["move"], initial_suggestion=initial_advice,
                          version=self.file.version, version_before=before, prediction=pred, plan=pending,
                          retired=sorted(self.retired), note=self.note, basis=clip(str(obj.get("basis","")),280),
                          attempts=attempts, enabled_next=self.active, auto=self.authorized, reasons=why,
                          program=program, proposal=active, first_status=first_status)
