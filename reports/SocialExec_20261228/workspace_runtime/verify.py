"""Read-only check of the design example on the original 208 full episodes.

Uses archived *outputs* of policy/guard calls, never executes a model's code.
Reuses the old consultation codecs where the public observation is recoverable.
No live route, provider fallback or result export. Optional HLE replay
restores the views missing from a subset of the historical receipts.
"""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from copy import deepcopy
from functools import partial
from pathlib import Path
from unittest.mock import patch

from socialrsi.experiments.socialexec_main import author, controller, free, native
from socialrsi.experiments.socialexec_main.native import dump, require, sha
from socialrsi.workspace.policy_file import decode

from .loop import Control, Decision, Review, decide, settle


ROOT = Path("runs/socialexec_main_20261227")


def stored_calls():
    index = {}
    db = (ROOT / "galaxy/loop.sqlite3").resolve()
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        sql = ("SELECT scenario,turn,body,sig,answer FROM req "
               "WHERE scenario LIKE 'full/%' AND state='ok'")
        for key, turn, body, sig, answer in con.execute(sql):
            require((key, turn) not in index and sha(body) == sig, "invalid receipt")
            index[key, turn] = (json.loads(body)["messages"], answer, sig)
    for path in (ROOT / "sybil/cache/full").glob("*/r*/*.json"):
        row = json.loads(path.read_bytes())
        key = row["key"], row["turn"]
        require(key not in index, "duplicate receipt")
        index[key] = (None, row["answer"], row["sig"])
    return index


def observation(game, seat, turn, history, calls):
    if game == "rhs":
        view = dict(seat=seat, role=seat, round=turn, people=["seeker", "hider"],
                    round_no=turn, max_rounds=50, round_history=history,
                    cumulative_payoff=sum(e["my_payoff"] for e in history))
        return dict(state=view, history=history)
    if calls and calls[0][0]:
        data = json.loads(calls[0][0][1]["content"])
        return dict(state=data["view"], history=data["history"])
    return None


def restore_views(case, record):
    """Replay only the submitted moves in an offline, networkless HLE container."""
    seat = case["evaluated_seat"]
    frames = {}
    with native.opening(case) as (env, state):
        for t in record["turns"]:
            obs = native.prompt.observation(env, state, seat, t["turn"])
            require(sha(dump(obs)) == t["visible_sha"], "HLE observation drift")
            if t["requests"]:
                frames[t["turn"]] = deepcopy(obs)
            native.games.advance(env, state, seat, t["move"])
            feedback = env.workspace_moves(state, seat)[len(obs["history"]):]
            require(feedback == t["feedback"], "HLE feedback drift")
        require(env.is_terminal(state) and env.score(state)["primary_score"] == record["score"],
                "HLE score drift")
    return frames


class RecordedPolicy:
    """Expose only the policy computations that occurred, never a new branch."""
    def __init__(self, step):
        self.step = step

    def current(self):
        return self.step["proposal"]

    def check(self, draft):
        require(draft == self.step["draft"], "draft drift before frozen check")
        return self.step["conflict"]

    def forecast(self, move):
        require(move == self.step["move"], "forecast requested for an unplayed move")
        return self.step["program_p"]


class Sessions:
    def __init__(self, agent, obs, pending, calls, attempts, counts):
        self.agent, self.obs, self.pending = agent, obs, pending
        self.calls, self.attempts, self.counts = calls, attempts, counts
        self.used = 0
        self.choice = {}
        agent.ask = self.reply
        agent.attempts = []

    def reply(self, turn, i, messages):
        require(i == self.used and self.agent.turn == turn, "request sequence")
        stored, answer, sig = self.calls[i]
        if stored is None:
            require(sha(dump(free.body(messages))) == sig, "free request drift")
        else:
            require(dump(stored) == dump(messages), "messages drift")
        require(sha(dump(messages)) == self.attempts[i]["prompt"], "prompt digest")
        self.used += 1
        self.counts["messages_checked"] += 1
        return answer

    def __call__(self, spec):
        a, obs = self.agent, self.obs
        kind = "decision" if isinstance(spec, Decision) else "guard"
        require(isinstance(spec, (Decision, Review)), "unknown session type")
        require(self.attempts[self.used]["kind"] == kind, "session order")
        self.counts[kind] += 1
        if obs is None:
            # The free Hanabi receipts do not include the original view.
            # Only consume the archived successful reply, never fake a legal set.
            require(a.game == "hanabi" and self.calls[self.used][0] is None, "no view")
            while self.attempts[self.used].get("invalid"):
                require(self.attempts[self.used]["kind"] == kind, "unexpected retry")
                self.used += 1
            attempt = self.attempts[self.used]
            require(attempt["kind"] == kind and not attempt.get("tool")
                    and not attempt.get("recovered_envelope"), "expected final reply")
            obj = decode(self.calls[self.used][1])
            self.used += 1
        elif isinstance(spec, Decision):
            a.count, a.misses = spec.control.actions, spec.control.misses
            data = a.observations(obs, a.turns, list(spec.reasons), self.pending)
            # Only Read was used in this cohort. No guest or base program needed.
            _, _, obj, _ = a.consult(None, None, obs, spec.proposal, data)
        else:
            obj = a.review(spec.draft, spec.evidence, obs, spec.proposal, self.pending)
        if isinstance(spec, Decision):
            self.choice = obj
            if isinstance(obj.get("note"), str):
                a.note = obj["note"][:650]
        return {**obj, "prediction": controller.forecast(obj)}


def replay(key, case, index, counts, restore):
    game, seat = case["benchmark"], case["evaluated_seat"]
    path = ROOT / "episodes/full" / (key + ".json")
    entry = json.loads(path.read_bytes())
    rec = entry["record"]
    files = native.read(native.OUT / "frozen" / game)
    require(rec["pair"] == case["pair_key"] and rec["opening"] == case["opening_sha256"]
            and rec["initial"] == sha(dump(files)), "case mismatch")
    frames = {}
    if restore and game == "hanabi" and entry["route"] == "sybil":
        frames = restore_views(case, rec)
        counts["restored_episodes"] += 1
    a = controller.SocialExec(game, files, author.docs(game), None)
    a.plans = controller.Plans(partial(native.update_references, game, seat))
    a.turns = []
    c, history = Control(), []
    counts["episodes"] += 1
    for n, t in enumerate(rec["turns"], 1):
        a.turn, a.enabled = n, c.enabled
        counts["moves"] += 1
        require(n == t["turn"] and t["version_before"] == t["version"] == a.ws.file.version,
                "this example requires unmodified policies")
        require(c.enabled == (t["proposal"]["status"] != "disabled"), "advice drift")
        attempts = t["attempts"]
        calls = []
        for i, item in enumerate(attempts):
            require(item.get("tool") in (None, "Read"), "unexpected tool")
            call = index.pop((f"full/{key}/r{i}", n))
            require(sha(call[1]) == item["reply"], "reply drift")
            calls.append(call)
        obs = frames.get(n) or observation(game, seat, n, history, calls)
        if obs is not None:
            require(sha(dump(obs)) == t["visible_sha"], "observation drift")
        else:
            require(not a.plans.active and not a.plans.outcomes, "plan needs original view")
        pending, due = a.plans.check(n, obs["state"] if obs else {})
        require(due == t["due"], "plan signal drift")
        invoke = Sessions(a, obs, pending, calls, attempts, counts)
        result = decide(c, n, due, RecordedPolicy(t), invoke)
        require(invoke.used == len(calls) == t["requests"] <= 5, "request count drift")
        if obs is not None:
            require(a.attempts == attempts, "tool or format repair drift")
        require(list(result.reasons) == t["reasons"] and result.move == t["move"]
                and result.program == t["program"] and result.program_p == t["program_p"]
                and result.prediction == t["prediction"] and a.note == t["note"], "choice drift")
        native.check_submission(game, seat, result.move, t["feedback"])
        actual = native.decision.new_feedback(game, t["feedback"])
        c = settle(result, actual)
        require(actual == t["actual"] and c == Control(t["auto"], t["enabled_next"],
                                                       t["count"], t["consecutive"]), "state drift")
        step = dict(turn=n, move=result.move, feedback=t["feedback"])
        for field in ("plan", "cancel_plans", "completed_plans"):
            step[field] = invoke.choice.get(field, None if field == "plan" else [])
            require(step[field] == t[field], "plan instruction drift")
        a.plans.advance(step)
        for field in ("plan_results", "plan_checks", "plan_outcomes"):
            require(step.get(field) == t.get(field), "plan tracking drift")
        a.turns.append(deepcopy(t))
        history = history + t["feedback"]
        counts["requests"] += len(calls)
        counts["no_request"] += not calls
        counts["handoffs"] += bool(result.reasons) and result.reasons[0] not in ("start", "manual")
        counts["overrides_at_review"] += result.move != result.draft
        counts["read"] += sum(item.get("tool") == "Read" for item in attempts)
        counts["plan_signals"] += bool(due)
    a.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-hanabi", action="store_true",
                        help="Requires the existing local socialexec-hle:54e7959 Docker image.")
    args = parser.parse_args()
    cases = json.loads((native.OUT / "conditions.json").read_bytes())
    calls, counts = stored_calls(), Counter()
    # The reference controller is used exclusively for context and answer codecs.
    with patch.object(controller, "Policy"), patch.object(
            controller.Workspace, "_test", side_effect=AssertionError("no guest allowed")):
        for key, case in sorted(cases.items()):
            replay(key, case, calls, counts, args.restore_hanabi)
    require(not calls and len(cases) == 208, "incomplete cohort")
    if args.restore_hanabi:
        require(counts["requests"] == counts["messages_checked"], "incomplete prompt check")
    print(dump(counts))


if __name__ == "__main__":
    main()
