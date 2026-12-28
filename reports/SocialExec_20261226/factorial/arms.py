"""Two independent switches on the H runtime. All guest edits keep the original validator."""
from socialrsi.experiments.socialexec_loop import gateway
from socialrsi.experiments.socialexec_loop.plan import require
from socialrsi.experiments.socialexec_skill.history import runtime
from .screen import files_for

ARMS = ("P80_Manual","Starter_Manual","Starter_Auto")


def manual_prompt(msgs,trial):
    system=msgs[0]["content"]
    start=system.index("Only you can authorize automation.")
    end=system.index("Only the active version acts.", start)
    system=(system[:start] + 'You make every final decision. Return ONE JSON object. '
            'Use {"move":"run","auto":false} to choose the active suggestion for this turn only, '
            'or set move to a legal native object to choose another move yourself. '
            'On every final decision set auto to false. Subsequent turns always return to you. '
            +system[end:])
    msgs[0]["content"]=system.replace('"auto":true','"auto":false').replace(
        "Choose auto separately for subsequent turns.","All decisions are for the current turn only.")
    gateway.wire(msgs,trial)


class Manual(runtime.Workspace):
    def send(self,op,data):
        # Deliberately do not repair invalid output. Only remove a valid delegation request.
        if op=="answer" and type(data) is dict and data.get("auto") is True:
            data=dict(data,auto=False)
        result=super().send(op,data)
        if op=="begin": require(result["request"],"automated manual mode")
        if op=="answer" and result.get("request") is False:
            require(result["auto"] is False,"manual mode delegated")
        return result


def play(job,arm,source,ask,event=lambda *_:None):
    require(arm in ARMS,"unknown arm")
    manual=arm.endswith("_Manual")
    def workspace(task):
        files=files_for(task,source if arm.startswith("Starter") else None)
        return (Manual if manual else runtime.Workspace)(task,files=files)
    def respond(k,t,trial,msgs,eligible):
        require(k==job.scenario,"scenario mismatch")
        if manual: manual_prompt(msgs,trial)
        return ask(arm+"/"+k,t,trial,msgs)
    try:
        r=runtime.episode(job,respond,workspace_factory=workspace,event=event)
        if manual:
            require(all(t["attempts"] and not t["auto"] for t in r["turns"]), "missed choice")
        return r
    except runtime.NoDecision as exc:
        return dict(score=None,failure="no_decision",turn=exc.turn,attempts=exc.attempts)
