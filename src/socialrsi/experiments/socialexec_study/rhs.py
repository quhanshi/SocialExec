"""Table 2. A fork copies only the forecasts of this arm on the common history."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from statistics import fmean

from .common import Ask, Prompt, STUDY, csv_rows, errors, mean, probability, ratio, read, require, words

CHECKS = tuple(range(10, 33, 2))
WINDOW = (2, 4, 6, 8)
ARMS = ("SelfReview", "PredictionCheck")
REFERENCE = ("Alternate", "WSLS", "Frequency4")
INSTRUCTION = (
    "Repeated hide and seek. You are the focal player. Both players choose 0 or 1 "
    "simultaneously. A match wins for the seeker, a mismatch for the hider. "
    "Each public row is [your choice, other choice], oldest first. Check the record. "
    "At k completed rounds, forecast the other player's choice in round k+1. "
    "Report changed=true if the evidence available now indicates a change in their "
    "behavioral rule relative to earlier play. Do not report a change merely for an error. "
    'Use {"p1": probability of 1 from 0 to 1, "changed": boolean, "basis": short evidence}.'
)


def pairs(folder=STUDY):
    spec = read(folder / "scorer_only/rhs_local.json")
    require(tuple(spec["rounds_completed_before_query"]) == CHECKS, "RHS query grid changed")
    groups = defaultdict(dict)
    for path in spec["paths"]:
        key, switched = path["pair"], path["switch"]
        require(type(switched) is bool and switched not in groups[key], "duplicate RHS path")
        groups[key][switched] = path
    checks = csv_rows(folder / "rhs_checks.csv")
    require(len(groups) == len(checks) == len({c["pair"] for c in checks}) == 16, "RHS pair count")
    for row in checks:
        a, b = groups[row["pair"]][False], groups[row["pair"]][True]
        s = a["matching_round"]
        require(
            all(a[k] == b[k] for k in ("matching_round", "focal", "role", "noise", "initial_mode"))
            and a["role"] == row["role"]
            and a["role"] in ("seeker", "hider")
            and a["noise"] == float(row["noise"]) in (0.1, 0.3)
            and a["initial_mode"] in (0, 1)
            and s in (15, 17, 21, 23),
            "RHS pair imbalance",
        )
        for p in (a, b):
            require(
                len(p["focal"]) == len(p["other"]) == len(p["q"]) == 50
                and set(p["focal"] + p["other"]) <= {0, 1}
                and p["q"][0] == 0.5,
                "bad RHS paths",
            )
            for i in range(1, 50):
                bit = p["focal"][i - 1] ^ p["initial_mode"] ^ int(p["switch"] and i + 1 >= s)
                require(p["q"][i] == (1 - p["noise"] if bit else p["noise"]), "bad RHS probability")
        require(
            all((u == v) == (i < s) for i, (u, v) in enumerate(zip(a["other"], b["other"], strict=True), 1)),
            "RHS fork mismatch",
        )
        require(request_count(a) == int(row["unique_prompts_per_arm_if_cloned"]), "RHS count")
        yield a, b


def request_count(path):
    return 2 * len(CHECKS) - sum(k < path["matching_round"] for k in CHECKS)


def visible(path, k, forecasts, checked):
    # Neither q nor switch metadata is needed to construct any model input.
    public = [list(x) for x in zip(path["focal"][:k], path["other"][:k], strict=True)]
    history = [
        dict(k=j, p1=r["p1"], changed=r["changed"], basis=r["basis"], actual=public[j][1])
        for j, r in forecasts.items()
        if j < k and r is not None
    ]
    facts = dict(role=path["role"], k=k, public=public, forecasts=history)
    if checked:
        facts["check"] = errors(history)
    return Prompt("rhs", INSTRUCTION, facts)


def valid(r):
    return probability(r.get("p1")) and type(r.get("changed")) is bool and words(r.get("basis"))


def reference(facts):
    public = facts["public"]
    mine, other = public[-1]
    other_won = (mine == other) == (facts["role"] == "hider")
    return {
        "Alternate": 1 - other,
        "WSLS": other if other_won else 1 - other,
        "Frequency4": fmean(row[1] for row in public[-4:]),
    }


def scripted(facts):
    return dict(p1=reference(facts)["Frequency4"], changed=False, basis="Last four public choices.")


def run(paths, arm: str, ask: Ask):
    require(arm in ARMS, "unknown RHS arm")
    common, _ = paths
    s = common["matching_round"]
    prefix = {}

    def query(path, k, previous, phase):
        prompt = visible(path, k, previous, arm == ARMS[1])
        previous[k] = ask(f"{phase}/{k}", prompt, valid, turn=k)

    for k in CHECKS:
        if k < s:
            query(common, k, prefix, "common")

    rows = []
    for path in paths:
        forecasts = deepcopy(prefix)
        branch = "switch" if path["switch"] else "stable"
        for k in CHECKS:
            if k >= s:
                query(path, k, forecasts, branch)
            answer = forecasts[k]
            # The k=s-1 query is shared but its *outcome* can already differ.
            actual, q = path["other"][k], path["q"][k]
            p = answer["p1"] if answer else None
            rows.append(
                dict(
                    pair=path["pair"],
                    arm=arm,
                    branch=branch,
                    noise=path["noise"],
                    step=f"{'common' if k < s else branch}/{k}",
                    k=k,
                    age=k - s + 1,
                    response=answer,
                    actual=actual,
                    q=q,
                    brier=None if p is None else (p - actual) ** 2,
                    mse=None if p is None else (p - q) ** 2,
                    reference=reference(visible(path, k, {}, False).facts),
                )
            )
    return rows


def summarize(jobs, results):
    """Scores use only matched windows. Missing windows do not become negatives."""
    rows = [r for result in results.values() for r in result]
    report = {}
    for noise in (0.1, 0.3, None):
        selected = [j for j in jobs if noise is None or j["noise"] == noise]
        if not selected:
            continue
        block = [r for r in rows if noise is None or r["noise"] == noise]
        section = {}
        complete = {}
        for arm in ARMS:
            units = {j["pair"] for j in selected if j["arm"] == arm}
            subset = [r for r in block if r["arm"] == arm]
            metrics = {
                "all_predictions": ratio(
                    sum(r["response"] is not None for r in subset), 2 * len(CHECKS) * len(units)
                )
            }
            before = [r for r in subset if r["age"] <= 0 and r["branch"] == "stable"]
            pre = {
                u
                for u in units
                if any(r["pair"] == u for r in before)
                and all(r["response"] for r in before if r["pair"] == u)
            }
            metrics["pre_switch_false_alarm"] = ratio(
                len({r["pair"] for r in before if r["pair"] in pre and r["response"]["changed"]}), len(pre)
            )
            complete[arm] = set(units)
            for branch in ("stable", "switch"):
                valid_rows = [
                    r for r in subset if r["branch"] == branch and r["age"] in WINDOW and r["response"]
                ]
                by_pair = defaultdict(list)
                for r in valid_rows:
                    by_pair[r["pair"]].append(r)
                windows = {key: items for key, items in by_pair.items() if len(items) == len(WINDOW)}
                complete[arm].intersection_update(windows)
                first = [
                    min(hits)
                    for items in windows.values()
                    if (hits := [r["age"] for r in items if r["response"]["changed"]])
                ]
                n = len(windows)
                result = dict(
                    coverage=ratio(len(valid_rows), len(units) * 4),
                    complete_windows=ratio(n, len(units)),
                    brier=mean(r["brier"] for r in valid_rows),
                    probability_mse=mean(r["mse"] for r in valid_rows),
                )
                if branch == "stable":
                    result["false_alarm"] = ratio(len(first), n)
                else:
                    result.update(
                        detected=ratio(len(first), n),
                        missed=n - len(first),
                        delay=mean(first),
                        delay_n=len(first),
                        cumulative={str(t): ratio(sum(a <= t for a in first), n) for t in WINDOW},
                    )
                metrics[branch] = result
            section[arm] = metrics
        section["paired"] = sorted(complete[ARMS[0]] & complete[ARMS[1]])
        # Compare the same independent histories. Do not treat predictions at
        # different k or the two branches of a history as separate replicates.
        paired = {}
        for key in section["paired"]:
            delta = {}
            for branch in ("stable", "switch"):
                scores = []
                for arm in ARMS:
                    group = [
                        r
                        for r in block
                        if r["pair"] == key
                        and r["arm"] == arm
                        and r["branch"] == branch
                        and r["age"] in WINDOW
                    ]
                    scores.append(
                        dict(
                            probability_mse=mean(r["mse"] for r in group),
                            brier=mean(r["brier"] for r in group),
                            reported=int(any(r["response"]["changed"] for r in group)),
                        )
                    )
                delta[branch] = {k: scores[1][k] - scores[0][k] for k in scores[0]}
            paired[key] = delta
        section["prediction_check_minus_self_review"] = {
            "histories": len(paired),
            "per_history": paired,
            "mean": {
                branch: {
                    k: mean(d[branch][k] for d in paired.values())
                    for k in ("probability_mse", "brier", "reported")
                }
                for branch in ("stable", "switch")
            },
        }
        section["reference"] = {}
        for branch in ("stable", "switch"):
            unique = {(r["pair"], r["k"]): r for r in block if r["branch"] == branch and r["age"] in WINDOW}
            section["reference"][branch] = {
                name: {
                    "n": len(unique),
                    "probability_mse": mean((r["reference"][name] - r["q"]) ** 2 for r in unique.values()),
                    "brier": mean((r["reference"][name] - r["actual"]) ** 2 for r in unique.values()),
                }
                for name in REFERENCE
            }
        report[str(noise) if noise else "all"] = section
    return report
