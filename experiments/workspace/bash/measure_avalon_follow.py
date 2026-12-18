"""Replay the new seeds, and localize first action differences without replaying programs."""
from collections import defaultdict
from itertools import zip_longest
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import avalon_follow as follow
import social_repeat
from measure_social import OUT, check, checked_rows, read, stats, summarize, write


def divergence(a, c):
    for i, (x, y) in enumerate(zip_longest(a["decision_events"], c["decision_events"]), 1):
        if not x or not y:
            return i, "incomplete"
        context = ("type", "mission", "proposal_round")
        check(all(x[k] == y[k] for k in context), "Different history before first action change")
        if x["type"] == "propose_team":
            if x["team"] != y["team"]:
                return i, "propose_team"
        elif x["type"] == "vote_team":
            check(x["team"] == y["team"], "Vote context changed")
            if x["evaluated_vote"] != y["evaluated_vote"]:
                return i, "vote_team"
        else:
            raise ValueError(x["type"])
        check(x == y, "Changed non-focal outcome before first action change")
    return 0, "same"


def paired(rows, directory):
    pairs = defaultdict(dict)
    for r in rows:
        key = r["opening_id"], r["repeat"]
        check(r["arm"] not in pairs[key], "Repeated arm")
        pairs[key][r["arm"]] = r
    detail = []
    for (case, wave), group in sorted(pairs.items()):
        a, c = group["A"], group["C"]
        check(a["focus"] == c["focus"] and a["env_seed"] == c["env_seed"], "Seat or seed changed")
        traces = [json.loads((directory/"transcripts"/(r["record_key"]+".json")).read_bytes())
                  for r in (a, c)]
        idx, action = divergence(*traces)
        delta = c["success"] - a["success"]
        check(idx or not delta or a["parse_failed"] or c["parse_failed"], "Unexplained outcome change")
        turns = [t for t in traces[1]["turns"] if t["round"] <= idx]
        detail.append(dict(opening=case, seed=wave, a=a["success"], c=c["success"], delta=delta,
                           first_index=idx, first_change=action, bash=c["bash"], python=c["python"],
                           bash_through_change=int(any(t["audit"] for t in turns)),
                           python_through_change=int(any(t["budget"]["python_exec_calls"] for t in turns))))
    return detail, pairs


def effects(pairs):
    result = []
    for k in ("success", "reached_three_quest_successes", "proposals_by_evaluated",
              "pure_good_proposals_by_evaluated", "good_team_approvals", "evil_team_rejections",
              "focal_input_tokens", "focal_output_tokens", "focal_reasoning_tokens"):
        grouped = defaultdict(list)
        wins = losses = a = c = 0
        for (case, seed), g in sorted(pairs.items()):
            x, y = int(g["A"][k]), int(g["C"][k])
            grouped[case].append(y - x)
            a += x
            c += y
            wins += y > x
            losses += y < x
        check(len(grouped) == 60 and all(len(v) == len(follow.SEEDS) for v in grouped.values()), "Unbalanced")
        values = [sum(v)/len(v) for v in grouped.values()]
        n = len(values)
        rng = Random(121836)
        factor = 100 if k in ("success", "reached_three_quest_successes") else 1
        boots = sorted(sum(rng.choices(values, k=n))*factor/n for _ in range(10000))
        result.append(dict(metric=k, clusters=n, pairs=len(pairs), a=a, c=c, c_higher=wins, c_lower=losses,
                           delta=round(sum(values)*factor/n, 3), lo=round(boots[249], 3), hi=round(boots[9749], 3)))
    return result


def initial_pairs():
    result = []
    for i in range(4):
        folder = social_repeat.directory(i) if i else follow.run.RUNS / "social_1214_v1"
        rows = [r for r in read(folder/"episodes.jsonl") if not r.get("error")
                and r["bench"] == "av" and r["arm"] in "AC"]
        for r in rows:
            r.update(stats(r, json.loads((folder/r["trace"]).read_bytes())))
        check(len(rows) == 120, "Incomplete initial Avalon data")
        result.extend(paired(rows, folder)[0])
    return result


def main():
    tasks, pairs = follow.design()
    folder = follow.DIRECTORY
    spec = json.loads((folder/"frozen_manifest.json").read_bytes())
    expected = follow.manifest(tasks, pairs, spec["docker"])
    check(all(spec[k] == json.loads(json.dumps(v)) for k, v in expected.items()), "Changed plan")
    rows, extra = checked_rows(folder, tasks, {})
    check(len(rows) == len(tasks), "Incomplete run")
    detail, grouped = paired(rows, folder)
    summary, _, _ = summarize(rows)
    comparison = effects(grouped)
    OUT.mkdir(exist_ok=True, parents=True)
    write(OUT/"avalon_follow.csv", sorted(rows, key=lambda r:r["record_key"]))
    write(OUT/"avalon_follow_summary.csv", summary)
    write(OUT/"avalon_follow_effects.csv", comparison)
    write(OUT/"avalon_follow_pairs.csv", detail)
    write(OUT/"avalon_initial_pairs.csv", initial_pairs())
    if extra:
        write(OUT/"avalon_follow_extra_attempts.csv", extra)
    print("Verified", len(rows), "episodes", len(extra), "other attempts")
    print(comparison[:2])


if __name__ == "__main__":
    main()
