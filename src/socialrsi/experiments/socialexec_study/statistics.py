"""Opening-weighted estimates. Every comparison starts from exact matched conditions."""

from __future__ import annotations

from collections import Counter, defaultdict
from random import Random
from statistics import fmean

from .common import mean, ratio
from .design import PILOT


def clustered(samples):
    by_opening = defaultdict(list)
    for unit, delta in samples:
        by_opening[unit].append(delta)
    effects = {key: fmean(by_opening[key]) for key in sorted(by_opening)}
    values = list(effects.values())
    n = len(values)
    ci = None
    if n >= 2:
        rand = Random(20261223)
        reps = sorted(fmean(rand.choices(values, k=n)) for _ in range(10000))
        ci = [reps[249], reps[9749]]
    return dict(
        mean=mean(values),
        openings=n,
        conditions=len(samples),
        per_opening=effects,
        bootstrap95=ci,
        leave_one_out={k: mean(v for j, v in effects.items() if j != k) for k in effects},
        win_draw_loss=[sum(v > 0 for v in values), values.count(0), sum(v < 0 for v in values)],
    )


def detail(results):
    turns = [t for game in results for t in game["turns"]]
    runs = [r for game in results for r in game["policy_runs"]]
    judged = [t for t in turns if t.get("draft") is not None]
    revealed = [t for t in turns if t.get("actual") is not None]
    predictions = [t["brier"] for t in revealed if t["brier"] is not None]
    edits = [r for g in results for r in g["revisions"]]
    return dict(
        endings=dict(Counter(r["termination"] for r in results)),
        decisions=len(turns),
        brier=mean(predictions),
        forecast_coverage=ratio(len(predictions), len(revealed)),
        changed_after_review=ratio(sum(t["draft"]["move"] != t["move"] for t in judged), len(judged)),
        spontaneous_plans=sum(bool(t.get("plan")) for t in turns),
        program_intents=sum(bool(t.get("program_intent")) for t in turns),
        revisions_saved=len(edits),
        revisions_run_later=sum(bool(r.get("later_runs")) for r in edits),
        revisions_changed_later=sum(bool(r.get("later_changed")) for r in edits),
        revisions_adopted_later=sum(bool(r.get("later_adopted")) for r in edits),
        later_executions=sum(r["later_execution"] for r in runs),
        changed_suggestions=ratio(
            sum(r.get("changed_suggestion") is True for r in runs),
            sum(r.get("changed_suggestion") is not None for r in runs),
        ),
        adopted_changed=ratio(
            sum(bool(r.get("changed_suggestion") and r["adopted"]) for r in runs),
            sum(r.get("changed_suggestion") is True for r in runs),
        ),
        model_calls=sum(t["model_calls"] for t in turns),
        tools=sum(len(t["tools"]) for t in turns),
    )


def history_detail(results):
    turns = [t for game in results for t in game["turns"]]
    attempts = [a for t in turns for a in t["attempts"]]
    return dict(
        endings=dict(Counter(r["termination"] for r in results)), decisions=len(turns),
        model_calls=len(attempts), tools=sum("pytest" in a for a in attempts),
        automatic_turns=sum(t["review"] is None for t in turns),
        replay_shown=sum(bool(a.get("saw_replay")) for a in attempts),
        installs=sum(t["edit"] == "install" for t in turns),
    )


def summarize(jobs, results, *, details=True):
    report = {}
    for name in sorted({j["benchmark"] for j in jobs}):
        specs = [j for j in jobs if j["benchmark"] == name]
        base = {j["pair_key"]: j["base_unit"] for j in specs}
        arms, comparisons, valid = {}, {}, defaultdict(dict)
        for row in specs:
            key = f"{row['condition']}/{row['arm']}"
            if key in results and results[key].get("score") is not None:
                valid[row["arm"]][row["pair_key"]] = results[key]
        planned = {j["arm"] for j in specs}
        primary = "HistoryReplay" if "HistoryReplay" in planned else "BothChecks"
        core = ("Text", "Program", "Generic", primary) if primary == "HistoryReplay" else PILOT
        common = set.intersection(*(set(valid[a]) for a in core))
        all_common = set.intersection(*(set(valid[a]) for a in planned))
        for arm in sorted({j["arm"] for j in specs}):
            data = valid[arm]
            scores = [(base[k], g["score"]) for k, g in data.items()]
            overall = clustered(scores)
            keys = {f"{j['condition']}/{arm}" for j in specs if j["arm"] == arm}
            failed = {
                key: results[key].get("failure", "missing_score")
                for key in sorted(keys)
                if key in results and results[key].get("score") is None
            }
            arms[arm] = dict(
                mean=overall["mean"],
                per_opening=overall["per_opening"],
                failed=failed,
                technical_failure=ratio(len(failed), len(keys & results.keys())),
                unfinished=sorted(keys - results.keys()),
                coverage=ratio(len(scores), len(base)),
                missing=sorted(set(base) - data.keys()),
                **((history_detail if arm == "HistoryReplay" else detail)(data.values()) if details else {}),
            )
        for other in sorted(set(arms) - {primary}):
            if primary not in arms:
                continue
            complete = valid[primary]
            shared = set(complete) & set(valid[other])
            diffs = {k: complete[k]["score"] - valid[other][k]["score"] for k in sorted(shared)}
            pairs = [(base[k], v) for k, v in diffs.items()]
            comparisons[f"{primary}-{other}"] = {
                **clustered(pairs),
                "unpaired": sorted(set(base) - shared),
                "per_condition": diffs,
                "four_arm_common": clustered([(base[k], diffs[k]) for k in sorted(common & shared)]),
                "all_arm_common": clustered([(base[k], diffs[k]) for k in sorted(all_common)]),
            }
        report[name] = dict(arms=arms, paired=comparisons)
    return report
