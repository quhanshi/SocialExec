"""Online checks of the model's own committed predictions, rebuilt before each seat turn."""
from __future__ import annotations

from math import fsum

from . import branches, feedback, unified
from .paths import digest

RECENT = 3
HIGH_CONFIDENCE = 0.8


def _comparison(entry, game, seat, moves):
    """Score the actual action only. A skipped response in a valid distribution has mass zero."""
    resolved = branches.resolve(entry, game, seat, moves)
    if resolved is None or not feedback._valid(game, resolved["observed"]):
        return None
    table = entry["comparison"]
    row = table["rows"][entry["comparison_committed"]]
    p = {label: weight for label, weight, _ in row["responses"]}
    labels = feedback.TARGETS[game][1]
    observed = resolved["observed"]
    # RHS is binary MSE. In a multiclass task use the full Brier sum over reply types.
    terms = (1,) if game == "rhs" else labels
    loss = fsum((p.get(k, 0) - (k == observed)) ** 2 for k in terms)
    top = max(p.values())
    missed = p.get(observed, 0) < top
    return dict(prediction=tuple(p.get(k, 0) for k in labels),
                action=None if game == "rhs" else row["action"], loss=loss,
                missed=missed, confident_miss=missed and top >= HIGH_CONFIDENCE)


def _profile(records, turn, version, game, *, probabilities):
    """Use a single script version and, in sequential games, the exact last action."""
    last = records[turn]
    history = [r for _, r in sorted(records.items()) if r["action"] == last["action"]]
    recent = history[-RECENT:]
    # A gap, a changed action condition or an unobserved reply breaks every streak.
    same = misses = confident = 0
    for i in range(turn, 0, -1):
        r = records.get(i)
        if not r or r["action"] != last["action"]:
            break
        distance = turn - i
        if same == distance and r["prediction"] == last["prediction"]:
            same += 1
        if misses == distance and r["missed"]:
            misses += 1
        if distance < RECENT and r["confident_miss"]:
            confident += 1
    reasons = []
    # Terminal CT replies end the negotiation. The live sample necessarily selects
    # for continued negotiation, so it must never trigger an acceptance-rate update.
    # Never request another review of old misses after the latest forecast recovered.
    if game != "ct" and last["missed"]:
        if misses >= RECENT:
            reasons.append("consecutive_misses")
        if confident >= 2:
            reasons.append("high_confidence_misses")
    stats = dict(version=version, turn=turn, resolved=len(history), recent_n=len(recent),
                 action=last["action"], unchanged_run=same, consecutive_misses=misses,
                 recent_confident_misses=confident, review_due=bool(reasons), reasons=reasons)
    if probabilities:
        stats.update(brier=fsum(r["loss"] for r in history) / len(history),
                     recent_brier=fsum(r["loss"] for r in recent) / len(recent),
                     last_brier=last["loss"], censored=game == "ct")
    else:
        stats.update(correct=sum(not r["missed"] for r in history),
                     recent_correct=sum(not r["missed"] for r in recent))
    return stats


def summarize(ws, moves):
    """Read a seat workspace immediately after begin_turn, before any new tool runs.

    Require a fresh reveal. Bound each lookup to the public prefix available at the
    next seat decision, even when reconstructing an old check from a longer trace.
    """
    game, seat = ws.forecast_benchmark, ws.seat
    if game not in feedback.TARGETS or not ws.audit:
        return {}
    ledger = [e for e in ws.audit if e["episode"] == ws.episode and e["seat"] == seat
              and e["round"] < ws.round]
    comparison = digest(ws.files[branches.SCRIPT]) if branches.ready(ws.files, ledger) else None
    # auto.py forecasts have no submitted-action binding. Only a simultaneous
    # prediction can be evaluated independently of which action the model chose.
    rule = (digest(ws.files[unified.AUTO]) if game == "rhs" and unified.check_ready(ws.files, ledger)
            else None)
    if not comparison and not rule:
        return {}
    windows = {view["round"]: (start, end)
               for (view, start), (_, end) in zip(ws._views, ws._views[1:])}
    distributions, labels = {}, {}
    for entry in ledger:
        t = entry["round"]
        if not entry.get("result_delivered") or t not in windows:
            continue
        start, end = windows[t]
        if not 0 <= start < end <= ws.move_count:
            continue
        table = entry.get("comparison")
        if (comparison and table and table["version"] == comparison and table["cursor"] == start
                and entry.get("comparison_committed") is not None):
            point = _comparison(entry, game, seat, moves[:end])
            if point:
                distributions[t] = point
        forecast = entry.get("forecast")
        if (rule and forecast and forecast["version"] == rule and forecast["cursor"] == start
                and forecast["benchmark"] == game and entry.get("forecast_committed")):
            actual = feedback.revealed(game, moves[:end], start, seat)
            if feedback._valid(game, actual):
                labels[t] = dict(action=None, prediction=forecast["value"],
                                 missed=forecast["value"] != actual, confident_miss=False)

    result = {}
    prior = ws.round - 1
    if prior in distributions:
        result["comparison"] = _profile(distributions, prior, comparison, game, probabilities=True)
    if prior in labels:
        result["rule"] = _profile(labels, prior, rule, game, probabilities=False)
    if result:
        result["review_due"] = any(s["review_due"] for s in result.values())
    return result


def render(stats):
    """Display bounded online evidence without copying guest strings or recommending an action."""
    lines = []
    for key, filename in (("comparison", branches.SCRIPT), ("rule", unified.AUTO)):
        s = stats.get(key)
        if not s:
            continue
        parts = [f"{filename} {s['version'][:8]}"]
        if s["action"] is not None:
            parts.append("same submitted action only, contexts may differ")
        if key == "comparison":
            parts.append(f"Brier (lower better) {s['brier']:.3f} over {s['resolved']}")
            if s["resolved"] > s["recent_n"]:
                parts.append(f"last {s['recent_n']} {s['recent_brier']:.3f}")
            if s["censored"]:
                parts.append("continued talks only, no acceptance rate")
        else:
            parts.append(f"online hits {s['correct']}/{s['resolved']}")
            if s["resolved"] > s["recent_n"]:
                parts.append(f"last {s['recent_n']} hits {s['recent_correct']}")
        if s["unchanged_run"] > 1:
            parts.append(f"identical predictions x{s['unchanged_run']}")
        if "consecutive_misses" in s["reasons"]:
            parts.append(f"{s['consecutive_misses']} consecutive misses")
        if "high_confidence_misses" in s["reasons"]:
            parts.append(f"{s['recent_confident_misses']} recent high-confidence misses")
        lines.append(" | ".join(parts))
    if stats.get("review_due"):
        lines.append("Check which assumption still fits new observations. You may keep, rerun, revise or "
                     "disable the script. A short run can be noisy. Choose your own action.")
    return "\n".join(lines)
