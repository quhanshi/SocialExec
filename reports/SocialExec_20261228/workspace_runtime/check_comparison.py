"""Check current CT decision packets offline. No access to the live study journal.

Reassemble CompareActions from its archived computations. Keep the independent
scoring checks outside the message builder. No strategy code is executed here.
"""
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from socialrsi.experiments.socialexec_main import action_comparison, author, controller, native
from socialrsi.experiments.socialexec_main.native import dump, require, sha
from ..ct_compare.decide import messages


# Commit debd350. Ordered by primary packet filename, then full / compare_actions.
# Each entry covers both prompt/answer hashes and the tool receipt hash.
SCRIPTED_ATTEMPTS = "a69cf4fa9e62efa4512f6192bd9c5de1e05f9b64e54311520c20df2119c36d1e"
ROOT = Path("runs/socialexec_ct_compare_20261228")


class RecordedEvaluation:
    game, after_move = "ct", True

    def __init__(self, version, packet):
        self.version = version
        self.rows = {dump(r["move"]): r for r in packet["evidence"]["actions"]}
        self.proposal = {k: v for k, v in packet["data"]["program"].items() if k != "status"}

    def propose(self, initial, obs):
        return dict(self.proposal)

    def evaluate_action(self, initial, obs, move):
        row = self.rows[dump(move)]
        return {k: row[k] for k in ("facts", "outcomes", "assumptions")}

    def forecast(self, initial, obs, move):
        return self.rows[dump(move)]["forecast"]


def check_packet(packet, version):
    data, evidence = packet["data"], packet["evidence"]
    require(set(data) == {"view", "history", "program", "draft"}, "unexpected fields")
    native.prompt.public_only(data)
    actions = [data["program"]["move"]]
    if data["draft"]["move"] != actions[0]:
        actions.append(data["draft"]["move"])
    obs = dict(state=data["view"], history=data["history"])
    program = RecordedEvaluation(version, packet)
    rebuilt = action_comparison.compare(program, data["view"], obs, actions)
    require(rebuilt == evidence, "action comparison drift")

    ordinary, hint, computed = [messages(packet, arm) for arm in ("ordinary", "hint", "computed")]
    require(ordinary[1] == hint[1] and ordinary[0] != hint[0], "unexpected hint contrast")
    require(hint[0] == computed[0], "comparison prompt drift")
    require(json.loads(hint[1]["content"]) == data, "unexpected hint evidence")
    require(json.loads(computed[1]["content"]) == dict(data, comparison=rebuilt),
            "only comparison should be added")
    return rebuilt["actions"]


def check_optional_tool(packet, files, version):
    """Script two replies on the selected openings, never infer voluntary use."""
    data, evidence = packet["data"], packet["evidence"]
    obs = dict(state=data["view"], history=data["history"])
    program = RecordedEvaluation(version, packet)
    moves = [row["move"] for row in evidence["actions"]]
    # Reuse the real dispatcher and messages, substitute all guest effects.
    attempts = []
    for comparison in (None, "compare_actions"):
        def answer(turn, index, msg):
            payload = json.loads(msg[1]["content"])
            require(turn == 1 and "draft" not in payload and "comparison" not in payload,
                    "preloaded evidence on tool path")
            if index == 0:
                require(not payload["operations"] and payload["program"] == dict(data["program"], status="ready"),
                        "wrong starting conditions")
                require(("CompareActions" in msg[0]["content"]) == (comparison is not None),
                        "tool description and permissions disagree")
                return dump(dict(tool="CompareActions", actions=moves))
            require(index == 1, "unexpected additional request")
            if comparison is not None:
                require(payload["operations"] == [evidence], "unexpected tool receipt")
            else:
                receipt, = payload["operations"]
                require(receipt.get("unchanged") and receipt.get("error"), "tool leaked into full")
            return dump(dict(move=moves[1], auto=True))

        with patch.object(controller, "Policy") as guard:
            guard.return_value.check.return_value = None
            options = controller.Options(comparison=comparison)
            a = controller.SocialExec("ct", files, author.docs("ct"), answer, options=options)
            try:
                pending = a.decide(obs, obs["state"], program, [])
                move, info = pending.move, pending.info
                require(move == moves[1] and info["reasons"] == ["start"] and info["auto"]
                        and info["requests"] == 2 and info["version"] == info["version_before"]
                        and info["program_p"] == evidence["actions"][1]["forecast"], "choice drift")
                attempts.append(info["attempts"])
            finally:
                a.close()
    return attempts


def main():
    checks = json.loads((ROOT / "checks.json").read_bytes())
    files = native.read(ROOT / f"workspace{checks['attempt']}")
    old = native.read(native.OUT / "frozen/ct")
    require(files["tests.py"] == old["tests.py"] and files["rules.py"].startswith(old["rules.py"])
            and sha(dump(files)) == checks["version"], "unexpected evaluator revision")
    version = sha(files["rules.py"])[:16]
    scripted = []
    for tag, expected in (("primary", (67, 80)), ("scope", (16, 32))):
        counts = Counter()
        for path in sorted((ROOT / "packets" / tag).glob("*.json")):
            packet = json.loads(path.read_bytes())
            rows = check_packet(packet, version)
            if tag == "primary" and len(rows) == 2:
                scripted.extend(check_optional_tool(packet, files, version))
                counts["scripted_tool_pairs"] += 1
            counts["packets"] += 1
            counts["distinct_pairs"] += len(rows) == 2
            for row, ref in zip(rows, checks["checks"][path.stem][tag], strict=True):
                require(row["move"] == ref["action"] and ref["match"]
                        and row["outcomes"][0]["gain"] == ref["reported"] == ref["expected"],
                        "archived native check mismatch")
                counts["actions"] += 1
        require((counts["packets"], counts["actions"]) == expected, "missing packets")
        if tag == "primary":
            require(counts["scripted_tool_pairs"] == 13, "changed historical disagreement set")
            require(sha(dump(scripted)) == SCRIPTED_ATTEMPTS, "scripted message or tool receipt drift")
        print(tag, dump(counts))


if __name__ == "__main__":
    main()
