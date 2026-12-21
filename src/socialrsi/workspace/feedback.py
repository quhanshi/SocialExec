"""Seat-local forecast accounting from explicit registrations and revealed moves only."""
from __future__ import annotations

import json
import re

from .paths import digest
from .unified import AUTO, _complete

MARKER = ".socialexec-forecast.json"
TARGETS = {
    "rhs": ("opponent choice", (0, 1)),
    "ct": ("opponent response", ("accept", "withdraw", "propose")),
    "hanabi": ("partner action", ("PLAY", "DISCARD", "REVEAL_COLOR", "REVEAL_RANK")),
}


def instruction(benchmark, *, compare=False):
    name, options = TARGETS[benchmark]
    cue = (f" In auto.py, optionally call w.predict(value) for next {name} "
           f"({'/'.join(map(str, options))}). Last registration per decision counts.")
    if compare:
        cue += (" For reusable comparisons write and run auto.py in one call."
                " Use w.predict(f, candidates={'x': f, 'y': g}) with up to 4 short names."
                " Each function predicts from its view alone. Recompute every turn."
                " Return None on missing history to skip a past view.")
        if benchmark == "rhs":
            cue += " view['round_history'] rows have round, my_choice, opponent_choice, my_payoff."
    return cue


def _valid(benchmark, value):
    return benchmark in TARGETS and any(type(value) is type(v) and value == v for v in TARGETS[benchmark][1])


def trial_truth(trials, benchmark, seat):
    """Earlier decision ids and the first observable reply before the next decision."""
    log = json.loads(trials)
    moves = log["moves"]
    views = log["views"][-64:]
    starts = [cursor for _, cursor in views]
    ends = starts[1:] + [len(moves)]
    return [(before.get("round"), revealed(benchmark, moves[:end], start, seat))
            for (before, start), end in zip(views, ends)]


def _candidates(rows, trials, benchmark, seat, *, limit=4):
    """Treat retrospective predictions as in-sample fits, never as earlier registrations."""
    if not isinstance(rows, dict) or not 1 <= len(rows) <= limit:
        return None
    actual = [v for _, v in trial_truth(trials, benchmark, seat)]
    result = {}
    for name, row in rows.items():
        if not (re.fullmatch(r"[A-Za-z0-9_-]{1,16}", name) and isinstance(row, dict)
                and "value" in row and (row["value"] is None or _valid(benchmark, row["value"]))):
            return None
        candidate = {"value": row["value"]}
        if "past" in row:
            past = row["past"]
            if not (isinstance(past, list) and len(past) == len(actual)
                    and all(v is None or _valid(benchmark, v) for v in past)):
                return None
            hits = [v == a for v, a in zip(past, actual) if v is not None and a is not None]
            candidate.update(fit_correct=sum(hits), fit_total=len(hits))
        result[name] = candidate
    return result


def _comparison(rows):
    parts = []
    for name, row in rows.items():
        value = "-" if row["value"] is None else row["value"]
        suffix = f" fit={row['fit_correct']}/{row['fit_total']}" if row.get("fit_total") else ""
        parts.append(f"{name}={value}{suffix}")
    if not any(row["value"] is not None for row in rows.values()):
        parts.append("All skipped this view. Check field names.")
    return "Candidates (fit on past views): " + ", ".join(parts)


def register(raw, entry, files, benchmark, cursor, *, trials=None, show_candidates=False, bind_rules=False,
             prior_rule=None, lean_rules=False):
    """The marker is untrusted. Only bind a valid value to the current file and observation."""
    if not raw:
        return ""
    try:
        max_bytes = 16384 if bind_rules else (8192 if trials is not None else 256)
        obj = json.loads(raw) if len(raw) <= max_bytes else None
    except (ValueError, RecursionError):
        obj = None
    if trials is not None:
        entry["forecast_attempted"] = True
    if not (isinstance(obj, dict) and AUTO in files and _complete(entry)
            and (trials is None or type(obj.get("round")) is int)
            and obj.get("version") == digest(files[AUTO]) and obj.get("round") == entry["round"]
            and _valid(benchmark, obj.get("value"))):
        return "Forecast rejected. Check the action type and auto.py version."
    rows = None
    if trials is not None and "candidates" in obj:
        rows = _candidates(obj["candidates"], trials, benchmark, entry["seat"], limit=10 if bind_rules else 4)
        if not rows:
            return "Forecast rejected. Check candidate names, types and past views."
    if bind_rules:
        from . import rules
        label = rules.bind(obj, rows, entry, benchmark, cursor, trials, prior_rule)
        if lean_rules and "forecast" in entry:
            from . import lean
            lean.annotate(entry["forecast"], obj)
        return label
    entry["forecast"] = dict(version=obj["version"], value=obj["value"], cursor=cursor, benchmark=benchmark)
    entry["script"] = AUTO
    msg = f"Forecast t{entry['round']}={obj['value']}"
    if rows:
        entry["forecast"]["candidates"] = rows
        entry["forecast"]["primary_function"] = obj.get("primary_function") is True
        entry["candidate_preview"] = show_candidates
        if show_candidates:
            msg += "\n" + _comparison(rows)
    return msg


def commit(entries, files):
    """One final version per decision. Editing without rerunning invalidates a prior forecast."""
    latest = next((e for e in reversed(entries) if "forecast" in e or e.get("forecast_attempted") or e.get("script") == AUTO
                   or AUTO in e["changed"] or AUTO in e["deleted"]), None)
    if (latest and latest.get("result_delivered") and "forecast" in latest and AUTO in files
            and latest["forecast"]["version"] == digest(files[AUTO])):
        latest["forecast_committed"] = True
        return latest["forecast"]
    return None


def revealed(benchmark, moves, cursor, seat):
    """Do not substitute a later opponent move for a missing immediate reply."""
    if not 0 <= cursor < len(moves):
        return None
    first = moves[cursor]
    if benchmark == "rhs":
        return first["opponent_choice"]
    if first["player"] != seat or cursor+1 >= len(moves):
        return None
    reply = moves[cursor+1]
    if reply["player"] == seat:
        return None
    return reply["action"] if benchmark == "ct" else reply["move"]["action_type"]


def summarize(audit, files, benchmark, moves, seat):
    """Rebuild from the checkpointed execution ledger, without mutable counters."""
    current = digest(files[AUTO]) if AUTO in files else None
    records = {}
    for e in audit:
        if not e.get("forecast_committed"):
            continue
        f = e["forecast"]
        if f["benchmark"] != benchmark or e["seat"] != seat:
            continue
        actual = revealed(benchmark, moves, f["cursor"], seat)
        if actual is not None:
            row = dict(turn=e["round"], version=f["version"], prediction=f["value"], observed=actual,
                       hit=f["value"] == actual)
            if benchmark == "rhs":
                own = moves[f["cursor"]]
                row.update(choice=own["my_choice"], payoff=own["my_payoff"])
            if f.get("candidates"):
                row["candidates"] = {k: v["value"] for k, v in f["candidates"].items()}
            if "primary" in f:
                row["primary"] = f["primary"]
            records[f["cursor"]] = row
    if not records:
        return {}
    last = records[max(records)]
    version = [r for r in records.values() if r["version"] == last["version"]]
    hits = [r["hit"] for r in version]
    misses = next((i for i, hit in enumerate(reversed(hits)) if hit), len(hits))
    stats = dict(**last, active_version=last["version"] == current, resolved=len(hits), correct=sum(hits),
                 recent_correct=sum(hits[-3:]), consecutive_misses=misses)
    if last.get("candidates"):
        scores = {}
        for name in last["candidates"]:
            scored = [r["candidates"][name] == r["observed"] for r in version
                      if r.get("candidates", {}).get(name) is not None]
            if scored:
                scores[name] = dict(correct=sum(scored), resolved=len(scored))
        stats["candidate_scores"] = scores
    return stats


def needs_review(stats, turn):
    return bool(stats and stats["active_version"] and not stats["hit"] and stats["turn"] == turn-1)


def render(stats, *, review=False):
    if not stats:
        return ""
    tag = "current" if stats["active_version"] else "previous"
    n = stats["resolved"]
    msg = (f"Last resolved forecast t{stats['turn']} ({tag} auto.py {stats['version'][:8]}): "
           f"predicted={stats['prediction']} observed={stats['observed']}")
    if "choice" in stats:
        msg += f" played={stats['choice']} reward={stats['payoff']:+d}"
    msg += f". This version: hits={stats['correct']}/{n} consecutive_misses={stats['consecutive_misses']}"
    if n > 3:
        msg += f" last3={stats['recent_correct']}/3"
    if review:
        if stats.get("candidate_scores"):
            msg += "\nRegistered candidate hits: " + " ".join(
                f"{k}={v['correct']}/{v['resolved']}" for k, v in stats["candidate_scores"].items())
        else:
            msg += "\nBefore deciding, check whether the evidence supports the script's suggestion under the task rules."
    return msg
