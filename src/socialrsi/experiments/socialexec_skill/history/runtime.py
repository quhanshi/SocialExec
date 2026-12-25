"""One optional historical receipt on the checked loop. The guest alone runs both rules."""
import json
from pathlib import Path
import threading

from socialrsi.agents.social_tom.local_baselines import python_session
from socialrsi.experiments.socialexec_loop import gateway, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.checked import runtime as checked
from socialrsi.experiments.socialexec_study import games
from socialrsi.experiments.socialexec_study.decision import legal, new_feedback

HERE = Path(__file__).resolve().parent
GUIDE = (HERE / "SKILL.md").read_text(encoding="utf8").strip()
NoDecision = checked.NoDecision


def checkout(task):
    files = checked.checkout(task)
    require(not {"checked_seat.py", "policy_replay.py"}.intersection(files), "guest name collision")
    files["checked_seat.py"] = files.pop("loop_seat.py")
    for name in ("loop_seat.py", "policy_replay.py"):
        files[name] = (HERE / "guest" / name).read_bytes().replace(b"\r\n", b"\n")
    return files


def validate(game, report, turns):
    """Only paired numeric aggregates may leave the workspace. No frame or outcome lists."""
    require(set(report) == {"all", "last8"} and type(turns) is int and 0 <= turns <= 100, "windows")
    for w, n in (("all", turns), ("last8", min(8, turns))):
        r = report[w]
        scalar = {"turns", "action_pairs", "different", "score_pairs", "forecast_pairs"}
        require(set(r) == scalar | {"net", "wins_on_changes", "brier", "invalid", "review", "delegate"}
                and all(type(r[k]) is int and 0 <= r[k] <= n for k in scalar), "non-numeric receipt")
        a, d, s, f = (r[k] for k in ("action_pairs", "different", "score_pairs", "forecast_pairs"))
        require(r["turns"] == n and d <= a and (s == f == a if game == "rhs" else s == 0 and f <= a-d),
                "inapplicable score")
        for k in ("net", "wins_on_changes", "brier", "invalid", "review", "delegate"):
            pair = r[k]
            if k == "net" and not s or k == "wins_on_changes" and not (s and d) or k == "brier" and not f:
                require(pair is None, "missing samples must be null")
                continue
            require(type(pair) is dict and set(pair) == {"old", "new"}, "pair keys")
            for v in pair.values():
                if k == "brier":
                    require(type(v) in (int, float) and 0 <= v <= 1, "Brier bounds")
                else:
                    require(type(v) is int and (-s <= v <= s if k == "net" else 0 <= v <= n),
                            "invalid comparison count")
        if s:
            wins = r["wins_on_changes"] or {"old": 0, "new": 0}
            require(sum(wins.values()) == d and r["net"]["new"] - r["net"]["old"]
                    == 2 * (wins["new"] - wins["old"]), "payoff mismatch")
    if turns <= 8:
        require(report["all"] == report["last8"], "short window mismatch")


class Workspace(checked.Workspace):
    def __init__(self, task, *, files=None):
        self.active, self.previous = "", None
        self.name, self.direct = task.benchmark, False
        self.session = python_session(plan.IMAGE, threading.BoundedSemaphore(1),
                                      files=checkout(task) if files is None else files, checked=True)
        self.tickets = {}
        self.since_change = 0
        self.latest = self.shadow_code = None
        self.shadow_n = 0

    def send(self, op, data):
        out = super().send(op, data)
        if op == "begin":
            self.tickets.clear()
            self.latest = None
            if out["request"]:
                require(("followup" in out) == bool(self.since_change), "missing follow-up")
                if self.since_change:
                    validate(self.name, out["followup"], self.since_change)
                require(("shadow" in out) == bool(self.shadow_code), "missing shadow review")
                if self.shadow_code:
                    validate(self.name, out["shadow"], self.shadow_n)
        if "tested" in out:
            ticket = out["tested"].get("ticket")
            self.latest = (ticket, data["code"]) if ticket else None
            require(bool(ticket) == ("replay" in out), "ticket/replay mismatch")
            if ticket:
                validate(self.name, out["replay"], out["turn"] - 1)
                require(ticket not in self.tickets, "duplicate ticket")
                self.tickets[ticket] = out["replay"]
        if out.get("changed"):
            self.since_change = 0
        if out.get("request") is False:
            if out["edit"] == "shadow":
                require(self.latest and data["tested"] == self.latest[0] and not out["changed"],
                        "shadow without latest ticket")
                self.shadow_code, self.shadow_n = self.latest[1], 0
            elif out["changed"] or out["edit"] == "drop":
                self.shadow_code, self.shadow_n = None, 0
            probe = out.get("shadow_prediction")
            require((probe is not None) == bool(self.shadow_code), "unexpected shadow output")
            if probe:
                require(probe["version"] == sha(self.shadow_code), "different shadow source")
        if op == "settle":
            require(("followup" in out) == (self.previous is not None), "missing paired outcome")
            if self.previous is not None:
                self.since_change += 1
                validate(self.name, out["followup"], self.since_change)
            require(("shadow" in out) == bool(self.shadow_code), "missing shadow settlement")
            if self.shadow_code:
                self.shadow_n += 1
                validate(self.name, out["shadow"], self.shadow_n)
        return out


def enrich(msgs, trial, followup, report, shadow, shadow_code):
    """Keep the original prompt byte-for-byte unless we have evidence to display."""
    u = json.loads(msgs[1]["content"])
    ticket = u.get("pytest", {}).get("ticket")
    if not (followup or report or shadow or ticket):
        return
    guide = [GUIDE] if followup or report or shadow else []
    if ticket:
        guide.append('Optional alternative to installation: {"edit":"shadow","tested":"<ticket>",'
                     '"move":"run","auto":true}. Use the same warning acknowledgement if needed. '
                     'Only the current rule acts. Track one tested draft on future observations, '
                     'replacing any tracked draft, without changing the rollback slot. '
                     'Use note for the trigger and what new evidence would change your mind.')
    if shadow:
        require(shadow_code and len(shadow_code.encode()) <= 2400, "missing draft")
        u.update(shadow=shadow, shadow_rule=shadow_code)
        guide.append('shadow compares the current rule (old) with the uninstalled shadow_rule (new) '
                     'on observations since tracking began. Keep to continue, or edit="drop" with '
                     'move and auto to discard it. To enable it submit shadow_rule as code in a new '
                     'test and authorize a fresh ticket. Changing the active rule ends tracking.')
    if followup:
        u["followup"] = followup
        guide.append("followup uses predictions recorded before outcomes since the last change. "
                     "Old is the previous rule and new is the current one. Manual actions may differ.")
    if report:
        u["replay"] = report
        guide.append("replay re-runs the currently active rule (old) and this tested draft (new) on "
                     "settled turns before this decision. It is in-sample, not a future test.")
    prompt.public_only(u)
    content = dump(u)
    require(not protocol.BAD.search(content), "sensitive string rejected")
    # checked.decide hashes this very message list after the callback returns.
    msgs[0]["content"] += "\n\n" + "\n".join(guide)
    msgs[1]["content"] = content
    gateway.wire(msgs, trial)


def decide(job, ws, obs, review, ask, show=True):
    shown = []

    def request(s, t, trial, msgs):
        ticket = json.loads(msgs[1]["content"]).get("pytest", {}).get("ticket")
        report = ws.tickets[ticket] if ticket and t > 1 else None
        shown.append(bool(show and report))
        enrich(msgs, trial, review.get("followup"), report if show else None,
               review.get("shadow"), ws.shadow_code)
        return ask(s, t, trial, msgs, bool(report))

    def annotate(attempts):
        for entry, visible in zip(attempts, shown, strict=True):
            entry["saw_replay"] = visible
            ticket = entry.get("pytest", {}).get("ticket")
            if ticket:
                entry["replay"] = ws.tickets[ticket]

    try:
        result, attempts = checked.decide(job, ws, obs, review, request)
    except NoDecision as exc:
        annotate(exc.attempts)
        raise
    annotate(attempts)
    return result, attempts


def episode(job, ask, show=True, event=lambda *args: None, *,
            opening=None, workspace_factory=None, record_rhs_q=False):
    """Same native scoring and decision limit as checked. Scorer-only state never enters a frame."""
    task = job.data
    name, seat = task.benchmark, task.evaluated_seat
    require(job.spec["split"] == "screen" and type(show) is bool, "development only")
    turns = []
    with (opening or games.opening)(task) as (game, state), (workspace_factory or Workspace)(task) as ws:
        while not game.is_terminal(state):
            t = len(turns) + 1
            require(t <= 100 and game.current_actor(state) == seat, "invalid turn")
            obs = prompt.observation(game, state, seat, t)
            result = ws.send("begin", obs)
            ws.verify(result)
            review, attempts = None, []
            if result["request"]:
                review = result
                result, attempts = decide(job, ws, obs, review, ask, show)
            require(result["turn"] == t and not result["request"]
                    and legal(name, obs["state"], result["move"]), "invalid action")
            games.advance(game, state, seat, result["move"])
            h, before = game.workspace_moves(state, seat), obs["history"]
            require(h[:len(before)] == before, "public history drift")
            feedback = h[len(before):]
            prompt.public_only(feedback)
            settled = ws.send("settle", feedback)
            require(settled["turn"] == t and new_feedback(name, feedback) == settled["y"], "misaligned event")
            turns.append(dict(**result, review=review, attempts=attempts, public_feedback=feedback,
                              settled=settled, observation_sha256=sha(dump(obs))))
            if record_rhs_q and name == "rhs":
                # The evaluator's probability is written only after settlement, never to the guest.
                turns[-1]["offline_q"] = state.history[-1]["q_truth"]
            event(t, result)
        raw = game.score(state)
        require(raw["primary_score"] is not None and not raw.get("parse_failed"), "missing score")
        require(name != "rhs" or len(turns) == 50, "RHS incomplete")
        if name == "hanabi" and raw["auxiliary_metrics"]["life_exhausted"]:
            require(raw["primary_score"] == 0, "life exhaustion must score zero")
        return dict(scenario=job.scenario, game=name, seat=seat, opening=task.opening_sha256,
                    pair=task.pair_key, score=raw["primary_score"], termination=raw["termination_reason"],
                    turns=turns, auxiliary=raw["auxiliary_metrics"])
