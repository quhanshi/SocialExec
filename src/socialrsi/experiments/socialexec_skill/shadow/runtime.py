"""Shadow-first policy control. Native games and private policy execution remain separate."""
import json
from pathlib import Path
from functools import partial

from socialrsi.experiments.socialexec_loop import gateway, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.checked import runtime as checked
from socialrsi.experiments.socialexec_skill.history import runtime as history
from socialrsi.experiments.socialexec_study import games

HERE = Path(__file__).resolve().parent
FREE, SHADOW = "F", "S"


def checkout(task, arm=SHADOW):
    require(arm in (FREE, SHADOW), "unknown authorization mode")
    files = history.checkout(task)
    require(not {"history_seat.py", "phase.py"}.intersection(files), "guest name collision")
    files["history_seat.py"] = files.pop("loop_seat.py")
    files["loop_seat.py"] = (HERE / "guest" / "loop_seat.py").read_bytes().replace(b"\r\n", b"\n")
    files["phase.py"] = f"REQUIRE_SHADOW = {arm == SHADOW}\n".encode()
    return files


class Workspace(history.Workspace):
    """The guest authorizes. The host checks identity and mirrors the two installed slots."""

    def __init__(self, task, arm=SHADOW):
        super().__init__(task, files=checkout(task, arm))
        self.arm = arm
        self._promoted = None

    def send(self, op, data):
        candidate, count = self.shadow_code, self.shadow_n
        out = super().send(op, data)
        if self.arm == SHADOW:
            require(out.get("edit") != "install", "direct activation bypass")
        if out.get("edit") == "promote":
            require(op == "answer" and data.get("edit") == "promote" and candidate and out["changed"]
                    and 1 <= count == out["observed_count"] and out["version"] == sha(candidate),
                    "untracked activation")
            report = out["activation_report"]
            checked.check_report(self.name, report, candidate)
            require(report.get("ticket") and report["preview"] == out["active"]
                    and (report["status"] != "warning" or data.get("accept_warning") is True),
                    "activation recheck mismatch")
            self._promoted = candidate
        return out

    def verify(self, result, reply=None):
        if result.get("edit") != "promote":
            return super().verify(result, reply)
        require(self._promoted and reply and reply.get("edit") == "promote", "unverified promotion")
        super().verify(dict(result, edit="install"), {"code": self._promoted})
        self._promoted = None


AUTHORIZATION = (
    '5. Authorize. To try a tested draft use {"edit":"shadow","tested":"<copy ticket>","move":"run","auto":true}. '
    'This starts prospective tracking. The active policy still acts. A warning needs accept_warning=true. '
    'Direct install is unavailable. At a later review decide whether to promote the tracked version, wait, or discard it. '
    'You can instead keep your current policy or play manually. Choose auto separately for subsequent turns.\n'
)
PROMOTION = (
    'To authorize the exact observed shadow_rule now, send {"edit":"promote","move":"run","auto":true} '
    'without code or ticket. It is tested again automatically. A warning needs accept_warning=true. '
    'Promotion takes effect before this move.'
)


def authorize_prompt(messages, user, arm, exposed):
    """Keep the shared draft-generating prompt identical until the first valid ticket."""
    text = messages[0]["content"]
    if exposed and arm == SHADOW:
        old = 'or "install" with tested=<latest ticket> from this same turn. Never install raw code.'
        require(text.count(old) == text.count("5. Authorize.") == text.count("6. Review.") == 1,
                "checked authorization instructions changed")
        text = text.replace(old, 'or "shadow" with tested=<latest ticket> from this same turn. '
                                 'A new draft cannot act immediately.')
        before, rest = text.split("5. Authorize.")
        text = before + AUTHORIZATION + "6. Review." + rest.split("6. Review.")[1]
        text = text.replace("Optional alternative to installation:", "To track the tested draft:")
    require(("shadow" in user) == ("shadow_rule" in user), "missing tracked source")
    if "shadow" in user:
        old = "To enable it submit shadow_rule as code in a new test and authorize a fresh ticket."
        require(text.count(old) == 1, "tracked authorization instructions changed")
        text = text.replace(old, PROMOTION)
    messages[0]["content"] = text
    require(set(user) <= protocol.USER | {"retry", "replies_left", "pytest", "draft_code",
                                          "followup", "shadow", "shadow_rule", "replay"},
            "unexpected message fields")
    prompt.public_only(user)
    require(not protocol.BAD.search(messages[1]["content"]), "sensitive string rejected")


def episode(job, request, *, arm=SHADOW, leader=None, opening=games.opening, progress=lambda *_: None):
    """Only the prompt prefix before the first viable draft can share a response in a pair."""
    require(job.data.run_mode == "study_development" and job.data.split == job.spec["split"] == "screen",
            "development only")
    if leader is None:
        leader = arm
    require(arm in (FREE, SHADOW) and leader in (FREE, SHADOW), "unknown arm")
    wire, fork = [], None

    def ask(scenario, turn, trial, messages, eligible):
        nonlocal fork
        user = json.loads(messages[1]["content"])
        require(scenario == job.scenario and user["game"] == job.data.benchmark
                and ("replay" in user) == eligible, "unmatched request")
        ticket = user.get("pytest", {}).get("ticket")
        if ticket and fork is None:
            fork = [turn, trial]
        authorize_prompt(messages, user, arm, fork is not None)
        owner = (arm if fork else leader) + scenario
        progress(turn, "ask" + str(trial))
        wire.append(dict(owner=owner, turn=turn, trial=trial,
                         wire_sha256=sha(gateway.wire(messages, trial)), ticket=ticket))
        return request(owner, turn, trial, messages)

    row = dict(arm=arm, scenario=job.scenario, game=job.data.benchmark,
               pair=job.data.pair_key, opening=job.data.opening_sha256, wire=wire)
    try:
        payload = history.episode(job, ask, opening=opening, workspace_factory=partial(Workspace, arm=arm),
                                  event=lambda turn, _: progress(turn, "action"), record_rhs_q=True)
    except history.NoDecision as err:
        return dict(**row, fork=fork, failed="no_decision", failed_turn=err.turn, failed_attempts=err.attempts)
    require(len(wire) == sum(len(t["attempts"]) for t in payload["turns"]), "unbound response")
    if job.data.benchmark == "rhs":
        require(payload["score"] == sum(t["public_feedback"][0]["my_payoff"] for t in payload["turns"]),
                "score mismatch")
        payload.pop("auxiliary")  # Match the original RHS pilot record exactly.
    return dict(**row, fork=fork, payload=payload)
