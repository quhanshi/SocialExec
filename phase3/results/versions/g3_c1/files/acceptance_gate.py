#!/usr/bin/env python3
"""Decide ACCEPT / COUNTER / REJECT from a pre-acceptance audit."""
import argparse, json, sys


def decide(d):
    y = float(d.get("your_points", 0))
    t = float(d.get("partner_points", 0))
    joint = float(d.get("joint_points", y + t))
    maxj = float(d.get("max_joint", joint))
    batna = float(d.get("your_batna", 0))
    deadline = bool(d.get("deadline_credible", False))
    counter = bool(d.get("counter_available", True))
    optimal = bool(d.get("proposal_is_joint_optimal", False))
    gap = maxj - joint
    if y < batna:
        return {"decision": "REJECT", "reason": f"offer {y:g} is below your BATNA {batna:g}"}
    if optimal or gap <= 1:
        return {"decision": "ACCEPT", "reason": f"joint-optimal/near-optimal (gap {gap:g}) and clears BATNA"}
    if deadline and not counter:
        return {"decision": "ACCEPT", "reason": "credible deadline and no counter can be locked before it"}
    if deadline and counter:
        return {"decision": "COUNTER", "reason": f"credible deadline but one joint-improving counter exists; gap {gap:g}"}
    return {"decision": "COUNTER", "reason": f"offer leaves {gap:g} joint points; make one counter before accepting"}


def selftest():
    assert decide({"your_points": 10, "partner_points": 10, "joint_points": 20, "max_joint": 22, "your_batna": 0})["decision"] == "COUNTER"
    assert decide({"your_points": 10, "partner_points": 10, "joint_points": 21, "max_joint": 22, "your_batna": 0})["decision"] == "ACCEPT"
    assert decide({"your_points": 5, "partner_points": 20, "joint_points": 25, "max_joint": 25, "your_batna": 10})["decision"] == "REJECT"
    assert decide({"your_points": 10, "partner_points": 10, "joint_points": 18, "max_joint": 22, "your_batna": 0, "deadline_credible": True, "counter_available": False})["decision"] == "ACCEPT"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    payload = json.loads(args.json) if args.json is not None else json.load(sys.stdin)
    print(json.dumps(decide(payload), indent=2))


if __name__ == "__main__":
    main()
