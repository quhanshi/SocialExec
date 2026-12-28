"""Hand-authored offline input fixtures for the real renderer."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from socialrsi.archive import repo_path
from .engine import evaluate
from .engine_numeric import payoff_model, solve, visible_offers
from .engine_state import reconstruct
from .sources import ROOT, load_snapshots


def _negotiation_fixture(snapshot: dict) -> dict:
    state = reconstruct(snapshot)
    model = payoff_model(state)
    options = solve(model, [])
    partner = state.seats[1]
    offers = visible_offers(model, state)
    standing = next((offer for offer in offers.values() if offer["active"] and offer["speaker"] == partner), None)
    cues = [source.id for source in state.sources.values() if source.speaker == partner and state.live(source.id)]
    actions = [{"id": "wait", "label": "Leave the issue open", "kind": "wait", "refs": ["TASK"]}]
    reactions = []
    if options.get("tied_optima"):
        terms = options["tied_optima"][0]
        actions.append({"id": "propose", "label": "Put one calculated feasible option to the other seat",
                        "kind": "propose", "refs": ["TASK"], "recipient": partner, "terms": terms})
        for kind in ("accept", "refuse", "delay"):
            reactions.append({"action": "propose", "actor": partner, "kind": kind, "refs": cues})
    if standing:
        actions.append({"id": "accept", "label": "Accept the currently available counterpart offer",
                        "kind": "accept", "refs": [standing["ref"]], "offer_ref": standing["ref"]})
    accept_now = standing and state.deadline == state.turn
    return {
        "draft_message": "I accept your offer as stated." if accept_now else "I cannot accept that yet. Could we confirm one complete plan?",
        "planned_action": "accept" if accept_now else "wait", "gaps": [], "actions": actions, "reactions": reactions,
    }


def _collaboration_fixture(snapshot: dict) -> dict:
    state = reconstruct(snapshot)
    task = state.task
    partner = state.seats[1]
    basis = [source.id for source in state.sources.values() if source.speaker == partner and state.live(source.id)]
    answer = None
    if "weighted scorecard" in " ".join(state.sources[ref].text for ref in basis):
        question = "Do we have a current infrastructure update on external connectivity and failover readiness?"
        later = "weighted scorecard"
        draft = f"{partner}, can you confirm current site connectivity and failover readiness now? I can own the scorecard after the reroute decision."
    elif "yesterday's calls with two of the friends" in task:
        question = "What were the exact availability windows, places and minimum durations from the two calls?"
        later = "dinner and travel arrangements"
        draft = f"{partner}, could you post the exact friend availability windows, places and minimum durations now? I can handle dinner and travel arrangements after the meeting schedule is set."
    else:
        question = "What closing conditions remain unfulfilled in the lead investor's current term sheet?"
        later = None
        draft = f"{partner}, could you state any remaining closing condition we must resolve before we select the lead?"
        for ref in basis:
            text = state.sources[ref].text
            if "all three are in hand" in text:
                answer = {"ref": ref, "quote": "all three are in hand", "effect": "supports"}
                draft = f"{partner}, thanks for confirming the closing conditions are in hand. I will use that update in the lead decision."
                break
    gap = {"id": "g1", "question": question,
           "holders": [{"role": partner, "refs": ["TASK", *basis]}], "answer": answer}
    assignment = {"task": later, "owner": state.seat, "when": "after the immediate decision"} if later else None
    actions = [
        {"id": "request", "kind": "ask_assign" if later else "ask", "label": "Ask for the decision input now",
         "refs": ["TASK", *basis], "recipient": partner, "asks": ["g1"], "assign": assignment},
        {"id": "defer", "kind": "assign" if later else "wait", "label": "Spend this turn on the secondary issue",
         "refs": ["TASK", *basis], "assign": assignment},
        {"id": "decide", "kind": "submit", "label": "Submit once the needed condition is known",
         "refs": ["TASK"], "requires": ["g1"]},
    ]
    reactions = [
        {"action": "request", "actor": partner, "kind": "disclose", "gap": "g1", "effect": "supports",
         "refs": ["TASK", *basis]},
        {"action": "request", "actor": partner, "kind": "delay", "gap": "g1", "refs": basis},
    ]
    return {
        "draft_message": draft, "planned_action": "decide" if answer else "request",
        "gaps": [gap], "actions": actions, "reactions": reactions,
    }


def fixture_for(snapshot: dict) -> dict:
    """Build a labeled fixture from visible text for offline engine and rendering tests."""
    if snapshot["experiment"] == "negotiation":
        return _negotiation_fixture(snapshot)
    return _collaboration_fixture(snapshot)


def write_traces(root: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    index = []
    for snapshot in load_snapshots(root):
        proposal = fixture_for(snapshot)
        feedback = evaluate(snapshot, proposal)
        artifact = {
            "input_status": "offline_test_fixture", "snapshot_id": snapshot["snapshot_id"],
            "visible_sha256": snapshot["visible_sha256"], "proposal": proposal, "feedback": feedback,
        }
        path = output / f"{snapshot['snapshot_id']}.json"
        path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        index.append({"snapshot_id": snapshot["snapshot_id"], "experiment": snapshot["experiment"],
                      "file": path.name, "valid": feedback["execution"]["valid"],
                      "branch_count": len(feedback["sim"]["branches"]),
                      "shown_chars": len(feedback["execution"]["shown"])})
    result = {"input_status": "offline_test_fixture", "snapshot_count": len(index), "traces": index}
    (output / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = write_traces(args.root, args.output or repo_path(args.root, "phase15/verification/engine_traces"))
    print(f"{result['snapshot_count']} offline fixture traces")


if __name__ == "__main__":
    main()
