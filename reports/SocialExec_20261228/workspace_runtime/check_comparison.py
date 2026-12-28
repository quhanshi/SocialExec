"""Check current CT decision packets offline. No access to the live study journal.

Reassemble CompareActions from its archived computations. Keep the independent
scoring checks outside the message builder. No strategy code is executed here.
"""
import json
from collections import Counter
from functools import partial
from pathlib import Path
from unittest.mock import patch

from socialrsi.experiments.socialexec_main import action_comparison, author, controller, native
from socialrsi.experiments.socialexec_main.native import dump, require, sha
from ..ct_compare.decide import messages
from .loop import Control, Decision, decide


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


def workspace_opening(agent, program, obs):
    """Exercise the new loop while retaining only the existing decision codec."""
    view = obs["state"]
    agent.turn, agent.turns, agent.attempts = 1, [], []
    agent.plans = controller.Plans(partial(native.update_references, "ct", view["seat"]))
    pending, due = agent.plans.check(1, view)

    class Policy:
        def current(self):
            return agent.proposal(program, view, obs)

        def check(self, move):
            return None  # same controlled absence of a conflict as on the original path

        def forecast(self, move):
            return program.forecast(view, obs, move)

    def invoke(spec):
        require(isinstance(spec, Decision), "unexpected review")
        data = agent.observations(obs, [], list(spec.reasons), pending)
        _, _, obj, _ = agent.consult(program, view, obs, spec.proposal, data)
        return obj

    return decide(Control(), 1, due, Policy(), invoke)


def check_optional_tool(packet, files, version):
    """Script two replies on the selected openings, never infer voluntary use."""
    data, evidence = packet["data"], packet["evidence"]
    obs = dict(state=data["view"], history=data["history"])
    program = RecordedEvaluation(version, packet)
    moves = [row["move"] for row in evidence["actions"]]
    # Reuse the real dispatcher and messages, substitute all guest effects.
    for mode in ("full", "compare_actions"):
        def answer(turn, index, msg):
            payload = json.loads(msg[1]["content"])
            require(turn == 1 and "draft" not in payload and "comparison" not in payload,
                    "preloaded evidence on tool path")
            if index == 0:
                require(not payload["operations"] and payload["program"] == dict(data["program"], status="ready"),
                        "wrong starting conditions")
                require(("CompareActions" in msg[0]["content"]) == (mode == "compare_actions"),
                        "tool description and permissions disagree")
                return dump(dict(tool="CompareActions", actions=moves))
            require(index == 1, "unexpected additional request")
            if mode == "compare_actions":
                require(payload["operations"] == [evidence], "unexpected tool receipt")
            else:
                receipt, = payload["operations"]
                require(receipt.get("unchanged") and receipt.get("error"), "tool leaked into full")
            return dump(dict(move=moves[1], auto=True))

        with patch.object(controller, "Policy") as guard:
            guard.return_value.check.return_value = None
            a = controller.SocialExec("ct", files, author.docs("ct"), answer, mode=mode)
            try:
                move, info = a.decide(obs, obs["state"], program, [])
                require(move == moves[1] and info["reasons"] == ["start"] and info["auto"]
                        and info["requests"] == 2 and info["version"] == info["version_before"]
                        and info["program_p"] == evidence["actions"][1]["forecast"], "choice drift")
            finally:
                a.close()
            b = controller.SocialExec("ct", files, author.docs("ct"), answer, mode=mode)
            try:
                result = workspace_opening(b, program, obs)
                require(b.attempts == info["attempts"] and list(result.reasons) == info["reasons"]
                        and result.move == move and result.control.auto == info["auto"]
                        and result.program == info["program"] and result.program_p == info["program_p"],
                        "workspace session or control flow drift")
            finally:
                b.close()


def main():
    checks = json.loads((ROOT / "checks.json").read_bytes())
    files = native.read(ROOT / f"workspace{checks['attempt']}")
    old = native.read(native.OUT / "frozen/ct")
    require(files["tests.py"] == old["tests.py"] and files["rules.py"].startswith(old["rules.py"])
            and sha(dump(files)) == checks["version"], "unexpected evaluator revision")
    version = sha(files["rules.py"])[:16]
    for tag, expected in (("primary", (67, 80)), ("scope", (16, 32))):
        counts = Counter()
        for path in sorted((ROOT / "packets" / tag).glob("*.json")):
            packet = json.loads(path.read_bytes())
            rows = check_packet(packet, version)
            if tag == "primary" and len(rows) == 2:
                check_optional_tool(packet, files, version)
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
        print(tag, dump(counts))


if __name__ == "__main__":
    main()
