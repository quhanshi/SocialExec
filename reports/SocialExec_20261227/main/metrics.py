"""Turn counts, matched forecast errors and per-game token use for the native panel."""
from collections import defaultdict
from math import ceil
from statistics import fmean
from .audit import CASES, export, require

COUNTS = ("turns","requests","automatic_without_request","program_actions","decisions_with_request",
          "handoffs","manual","manual_runs","chose_and_delegated","periodic","forecast_trigger","plan_review","plan_only",
          "interrupted_for_plan","trigger_true","invalid_program","policy_review","plans",
          "conflicts","changed_on_review","tools","edits","comparisons","shadow_turns",
          "fallback","no_advice","advice_disabled","overrides","observable","invalid_json_or_move","recovered_envelope",
          "not_applicable","no_response","input_tokens","output_tokens","reasoning_in_output","truncated")


def by_opening(items, get):
    totals = defaultdict(list)
    for item in items:
        totals[CASES[item["key"]]["opening_sha256"]].append(get(item))
    return fmean(fmean(v) for v in totals.values()) if totals else None


def summarize(items):
    summary = dict(games=len(items), openings=len({CASES[r["key"]]["opening_sha256"] for r in items}),
                   played=sum(bool(r["turns"]) for r in items), score=by_opening(items,lambda r:r["score"]))
    summary.update({k:sum(row[k] for row in items if k in row) for k in COUNTS if any(k in row for row in items)})
    if "manual" in summary:
        summary["max_manual_run"] = max(r.get("longest_manual_run",0) for r in items)
    for name in ("program","model","common_program","common_model"):
        count = sum(r[name+"_scored"] for r in items)
        total = sum(r[name+"_scored"]*r[name+"_brier"] for r in items if r[name+"_scored"])
        summary[name+"_scored"] = count
        summary[name+"_brier"] = total/count if count else None
    require(summary["common_model_scored"] == summary["common_program_scored"], "unequal forecast coverage")
    return summary


def tokens(row):
    return row["input_tokens"] + row["output_tokens"]


def efficiency(group, text, setup):
    pairs = [r for r in group if r["key"] in text]
    result = dict(games=len(pairs), development_input=sum(r["input_tokens"] for r in setup),
                  development_output=sum(r["output_tokens"] for r in setup))
    if not pairs:
        return result
    for key in ("input_tokens","output_tokens","reasoning_in_output","requests"):
        result[key] = by_opening(pairs, lambda r:r[key])
        result["text_"+key] = by_opening(pairs, lambda r:text[r["key"]][key])
    delta = by_opening(pairs, lambda r:tokens(text[r["key"]])-tokens(r))
    base = by_opening(pairs, lambda r:tokens(text[r["key"]]))
    result.update(saved_tokens=delta, saved_fraction=delta/base if base else None,
                  score_delta=by_opening(pairs,lambda r:r["score"]-text[r["key"]]["score"]),
                  marginal_token_crossover=ceil(sum(map(tokens,setup))/delta) if delta>0 else None)
    return result


def write(data, stages):
    text = {r["key"]:r for r in data if r["arm"] == "text"}
    groups = defaultdict(list)
    for r in data:
        groups[r["arm"],r["benchmark"]].append(r)
    summary, costs = [], []
    for (arm, game), group in sorted(groups.items()):
        summary.append(dict(arm=arm,benchmark=game,**summarize(group)))
        if arm in ("main","full","intent","scope"):
            preparation = [r for r in stages if r["arm"] in ("author","repair") and r["benchmark"] == game]
            costs.append(dict(arm=arm,benchmark=game,**efficiency(group,text,preparation)))
    export("process.csv", summary)
    export("efficiency.csv", costs)
