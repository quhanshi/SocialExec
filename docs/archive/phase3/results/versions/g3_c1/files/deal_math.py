#!/usr/bin/env python3
"""Audit a two-party allocation for joint optimality and counter candidates."""
import argparse, itertools, json, sys


def load(args):
    if args.json is not None:
        return json.loads(args.json)
    return json.load(sys.stdin)


def points(items, combo):
    you = sum(int(it["you"]) * c for it, c in zip(items, combo))
    them = sum(int(it["them"]) * (int(it["count"]) - c) for it, c in zip(items, combo))
    return you, them


def allocation(items, combo):
    parts = [f'{it["name"]}={c}' for it, c in zip(items, combo) if c]
    return ", ".join(parts) or "none"


def analyze(payload):
    items = payload["items"]
    if not isinstance(items, list) or not items:
        raise ValueError("items must be a non-empty list")
    for it in items:
        for key in ("name", "count", "you", "them"):
            if key not in it:
                raise ValueError(f"missing {key}")
        if int(it["count"]) < 0:
            raise ValueError("count must be non-negative")
    total_combos = 1
    for it in items:
        total_combos *= int(it["count"]) + 1
    if total_combos > 500000:
        raise ValueError("too many combinations; reduce counts")
    best_joint = -1
    best_you = -1
    best_you_combo = None
    joint_allocs = []
    ranges = [range(int(it["count"]) + 1) for it in items]
    for combo in itertools.product(*ranges):
        y, t = points(items, combo)
        j = y + t
        if j > best_joint:
            best_joint = j
            joint_allocs = [(y, t, combo)]
        elif j == best_joint:
            joint_allocs.append((y, t, combo))
        if y > best_you:
            best_you = y
            best_you_combo = combo
    out = {
        "max_joint": best_joint,
        "best_for_you": {
            "you": best_you,
            "allocation": allocation(items, best_you_combo),
        },
        "joint_optimal_count": len(joint_allocs),
    }
    proposal = payload.get("proposal")
    if proposal:
        you_alloc = proposal.get("you", {})
        them_alloc = proposal.get("them", {})
        combo = []
        for it in items:
            name = it["name"]
            c = int(you_alloc.get(name, 0))
            if c < 0 or c > int(it["count"]):
                raise ValueError(f"invalid proposal count for {name}")
            if name in them_alloc and int(them_alloc[name]) != int(it["count"]) - c:
                raise ValueError(f"proposal does not partition {name}")
            combo.append(c)
        py, pt = points(items, combo)
        pj = py + pt
        out["proposal"] = {
            "you": py,
            "them": pt,
            "joint": pj,
            "gap_to_max": best_joint - pj,
            "is_joint_optimal": pj == best_joint,
            "allocation": allocation(items, combo),
        }
        cands = [a for a in joint_allocs if a[1] >= pt]
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        out["counter_candidates"] = [
            {"you": y, "them": t, "joint": y + t, "allocation": allocation(items, combo)}
            for y, t, combo in cands[:5]
        ]
        out["best_joint_allocations"] = [
            {"you": y, "them": t, "joint": y + t, "allocation": allocation(items, combo)}
            for y, t, combo in sorted(joint_allocs, key=lambda x: x[0], reverse=True)[:5]
        ]
    return out


def selftest():
    p = {
        "items": [{"name": "A", "count": 3, "you": 5, "them": 3}],
        "proposal": {"you": {"A": 1}, "them": {"A": 2}},
    }
    r = analyze(p)
    assert r["max_joint"] == 15
    assert r["proposal"]["joint"] == 11
    assert not r["proposal"]["is_joint_optimal"]
    p2 = {
        "items": [
            {"name": "A", "count": 2, "you": 5, "them": 1},
            {"name": "B", "count": 2, "you": 1, "them": 5},
        ]
    }
    r2 = analyze(p2)
    assert r2["max_joint"] == 20
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    print(json.dumps(analyze(load(args)), indent=2))


if __name__ == "__main__":
    main()
