"""Offline task structure. Initial ballots and scoring labels never enter a new model request."""
from collections import Counter
from itertools import combinations
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from measure_social import run, check, read, write, OUT


def sources():
    for suffix in ("", "repeat1_", "repeat2_", "repeat3_", "long0_", "long1_", "long2_",
                   "long3_", "confirm_long_", "avalon_follow_"):
        directory = run.RUNS/("social_1214_"+suffix+"v1")
        for r in read(directory/"episodes.jsonl"):
            if not r.get("error") and r["bench"] in ("hb","av") and r["arm"] in ("A","C"):
                yield r, json.loads((directory/r["trace"]).read_bytes())


def possible_pairs(seat, failures):
    """The focal Servant is good. Every failed quest contains at least one evil player."""
    return [set(pair) for pair in combinations(sorted(set(range(5))-{seat}),2)
            if all(set(pair).intersection(team) for team in failures)]


def proposals(r, tr):
    failures = [e for e in tr["public_events"] if e["type"] == "quest_result" and not e["succeeded"]]
    eligible = False
    for action in tr["decision_events"]:
        if action["type"] != "propose_team":
            continue
        mission = action["mission"]
        past = [e["team"] for e in failures if e["mission"] < mission]
        pairs = possible_pairs(r["evaluated_seat"], past)
        check(pairs, "Inconsistent constraints")
        team = set(action["team"])
        allowed = sum(not team.intersection(p) for p in pairs)
        pure = int(action["pure_good_offline"])
        check(not pure or allowed, "Excluded true pair")
        first = not eligible and mission >= 2 and len(team) == 3
        eligible |= first
        yield dict(key=r["record_key"], arm=r["arm"], seed=r["repeat"], mission=mission,
                   first_eligible=int(first), size=len(team), earlier_failures=len(past),
                   possible_pairs=len(pairs), compatible_with_pure_team=allowed,
                   impossible_pure=int(not allowed), actual_pure=pure)


def main():
    tasks = {q.id:q for q in run.hb.load_hiddenbench_tasks()}
    paired, decisions = {}, []
    initial = {}
    for r,tr in sources():
        if r["bench"] == "av":
            items = list(proposals(r,tr))
            check(len(items) == r["proposals_by_evaluated"] and sum(t["actual_pure"] for t in items)
                  == r["pure_good_proposals_by_evaluated"], "Proposal mismatch")
            decisions.extend(items)
            continue
        key = r["rounds"], r["question"], r["seed"]
        q = tasks[r["question"]]
        ballots = tr["initial_votes"]
        k = r["focus"]
        correct = int(ballots[k]["vote"] == q.correct_answer)
        peers = sum(v["vote"] == q.correct_answer for seat,v in ballots.items() if seat != k)
        check(correct == r["evaluated_initial_correct"], "Initial score")
        check(initial.setdefault(key,ballots) == ballots, "Opening votes changed")
        entry = paired.setdefault(key,dict(rounds=r["rounds"],question=r["question"],seed=r["seed"],
                                          focus=k, initial_correct=correct, peers_correct=peers))
        check(k == entry["focus"], "Focus mismatch")
        entry[r["arm"]] = r["success"]
    check(len(paired)==636 and all("A" in v and "C" in v for v in paired.values()), "Missing pairs")
    rows = [paired[k] for k in sorted(paired)]
    write(OUT/"hb_initial.csv", rows)
    write(OUT/"avalon_constraints.csv", sorted(decisions, key=lambda r:(r["key"],r["mission"])))
    for length in (2,15):
        for subgroup in ("none","some","self"):
            group = [r for r in rows if r["rounds"]==length and
                     ("self" if r["initial_correct"] else "some" if r["peers_correct"] else "none") == subgroup]
            print(length,subgroup,len(group),sum(r["A"] for r in group),sum(r["C"] for r in group))
    for arm in "AC":
        for scope in ("all","first","after_fail"):
            g = [r for r in decisions if r["arm"]==arm and
                 (scope=="all" or (r["first_eligible"] if scope=="first" else r["earlier_failures"]))]
            print(arm,scope,len(g),Counter(r["possible_pairs"] for r in g),
                  sum(r["impossible_pure"] for r in g),sum(r["actual_pure"] for r in g))


if __name__ == "__main__":
    main()
