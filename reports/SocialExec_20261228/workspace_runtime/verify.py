"""Replay archived full episodes through the production decision and settlement path.

Only the policy calls and model replies are prerecorded. Native environments
advance the returned moves and recompute the public feedback and final scores.
By default replay CT and RHS. Add --restore-hanabi for all 208 episodes.
No live routes or credential lookups. Stop at the first difference.
"""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing, nullcontext
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from socialrsi.experiments.socialexec_main import author, controller, episode, free, native
from socialrsi.experiments.socialexec_main.native import dump, require, sha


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


def exact(actual, expected, where):
    """Use the ledger's canonical serialization, including types and missing fields."""
    if dump(actual) != dump(expected):
        fields = sorted(k for k in actual.keys() | expected.keys()
                        if k not in actual or k not in expected or dump(actual[k]) != dump(expected[k]))
        raise RuntimeError(f"{where}: drift in {fields}")


class Replay:
    """Serve only the recorded calls for the next uncommitted public turn."""

    def __init__(self, key, record, index, counts, version):
        self.key = key
        self.version = version
        self.checked = False
        self.steps = record["turns"]
        self.index = index
        self.counts = counts
        self.position = self.attempt = 0

    @property
    def current(self):
        return self.steps[self.position]

    def receipt(self, turn, i):
        where = f"{self.key}/{turn}/r{i}"
        key = (f"full/{self.key}/r{i}", turn)
        require(key in self.index, where + ": missing receipt")
        call = self.index.pop(key)
        require(sha(call[1]) == self.current["attempts"][i]["reply"], where + ": answer drift")
        return call

    def reply(self, turn, i, messages):
        where = f"{self.key}/{turn}/r{i}"
        require(turn == self.position + 1 and i == self.attempt < self.current["requests"],
                where + ": unexpected request")
        stored, answer, sig = self.receipt(turn, i)
        if stored is None:
            require(sha(dump(free.body(messages))) == sig, where + ": free request drift")
        else:
            require(dump(stored) == dump(messages), where + ": messages drift")
        require(sha(dump(messages)) == self.current["attempts"][i]["prompt"], where + ": prompt digest")
        self.counts["messages_checked"] += 1
        self.attempt += 1
        return answer

    def propose(self, initial, obs):
        proposal = self.current["proposal"]
        require(proposal["status"] == "ready", self.key + ": unavailable policy invoked")
        return {k: deepcopy(v) for k, v in proposal.items() if k != "status"}

    def check(self, view, draft):
        require(not self.checked and draft == self.current["draft"], self.key + ": draft drift before check")
        self.checked = True
        return self.current["conflict"]

    def forecast(self, initial, obs, move):
        require(move == self.current["move"], self.key + ": unplayed move")
        return self.current["program_p"]

    def close(self):
        pass

    def committed(self, step):
        """Require the actual runtime output, not a copy of the saved step, as history."""
        where = f"{self.key}/{self.position + 1}"
        exact(step, self.current, where)
        require(self.checked, where + ": missing frozen conflict check")
        self.checked = False
        require(self.attempt == step["requests"] == len(step["attempts"]) <= 5,
                where + ": request count drift")
        self.counts["moves"] += 1
        self.counts["requests"] += self.attempt
        self.counts["no_request"] += not self.attempt
        self.counts["decision"] += bool(step["reasons"])
        self.counts["handoffs"] += bool(step["reasons"]) and step["reasons"][0] not in ("start", "manual")
        self.counts["guard"] += bool(step["conflict"])
        self.counts["overrides_at_review"] += step["move"] != step["draft"]
        self.counts["read"] += sum(a.get("tool") == "Read" for a in step["attempts"])
        self.counts["plan_signals"] += bool(step["due"])
        self.position += 1
        self.attempt = 0


def replay(key, case, index, counts, restore):
    game = case["benchmark"]
    entry = json.loads((ROOT / "episodes/full" / (key + ".json")).read_bytes())
    rec = entry["record"]
    files = native.read(native.OUT / "frozen" / game)
    require(rec["pair"] == case["pair_key"] and rec["opening"] == case["opening_sha256"]
            and rec["initial"] == sha(dump(files)), key + ": case mismatch")
    tape = Replay(key, rec, index, counts, sha(files["rules.py"])[:16])
    for n, t in enumerate(tape.steps, 1):
        require(t["turn"] == n and t["version_before"] == t["version"] == tape.version
                and all(a.get("tool") in (None, "Read") for a in t["attempts"]),
                f"{key}/{n}: only unchanged archived policies can be replayed")
    if game == "hanabi" and not restore:
        # No hidden state or synthetic observations. Only check receipt integrity.
        for n, step in enumerate(tape.steps, 1):
            for i in range(len(step["attempts"])):
                tape.receipt(n, i)
                counts["answer_only"] += 1
            tape.position += 1
        counts["episodes_skipped"] += 1
        return
    with patch.object(controller, "Policy", return_value=tape), \
            patch.object(episode, "Policy", return_value=nullcontext(tape)):
        agent = controller.SocialExec(game, files, author.docs(game), tape.reply)
        # Never pass trace= here: that path forces saved moves, bypassing decide.
        result = episode.run(case, files, agent, progress=tape.committed)
        exact(result, rec, key)
    require(tape.position == len(tape.steps), key + ": incomplete episode")
    counts["episodes"] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-hanabi", action="store_true",
                        help="Recompute all Hanabi turns and scores with the local socialexec-hle:54e7959 image.")
    args = parser.parse_args()
    cases = json.loads((native.OUT / "conditions.json").read_bytes())
    calls, counts = stored_calls(), Counter()
    with patch.object(controller.Workspace, "_test", side_effect=AssertionError("no guest allowed")):
        for key, case in sorted(cases.items()):
            replay(key, case, calls, counts, args.restore_hanabi)
    require(not calls and len(cases) == 208, "incomplete cohort")
    require(counts["messages_checked"] == counts["requests"] == 2600 - counts["answer_only"],
            "incomplete prompt check")
    expected = (208, 6100, 2600) if args.restore_hanabi else (136, 3503, 1606)
    require((counts["episodes"], counts["moves"], counts["messages_checked"]) == expected,
            "incomplete native replay")
    print(dump(counts))


if __name__ == "__main__":
    main()
