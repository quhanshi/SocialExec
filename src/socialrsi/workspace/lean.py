"""V4.3 evidence projection. Only consume validated, seat-local forecasts. No policy."""
import json
import re

from . import feedback, parallel, unified
from .paths import digest


def instruction(benchmark):
    target, options = feedback.TARGETS[benchmark]
    args = "f(my,opp) gets prior choice lists oldest first" if benchmark == "rhs" else "f(view) gets a seat dict"
    return (
        f"For repeated decisions test your own short rules for {target} ({'/'.join(map(str, options))}) "
        "together in one Bash call:\npython -m w <<'PY'\nimport w\n"
        f"# define functions here. {args}. Return None if missing data.\n"
        "w.test({'a':f,'b':g},use='a')\nPY\n"
        "1-10 names up to 16 chars. auto.py runs on fresh data before each turn. "
        "Use the evidence and answer directly when sufficient. Past fit can overfit. You decide the action. "
        "For a new hypothesis, resubmit or python -m w use NAME to stage trial.py. "
        "Adopt via python -m w promote alone. Remove trial.py to discard, rename auto.py to stop. "
        "Full comparison: cat _runs/rules.txt. Data: w.c, w.moves, w.trials. Notes: w.note."
    )


def reuse_instruction(benchmark, ws):
    """Change instructions at turn boundaries only. Keep normal tools and the native action."""
    if unified.check_ready(ws.files, ws.audit):
        return (
            "Decide from the visible history and this turn's private checks. "
            "You may override any forecast. Past fit can overfit. "
            "Return the native action now unless a new calculation could change it. "
            "Skip file inspection and repeated reads. Bash remains available. "
            "For a trial use python -m w use NAME or submit Python via python -m w with "
            "import w and w.test(rules,use='NAME'). "
            "Adopt a trial with python -m w promote alone, which also runs it. Rename auto.py to pause."
        )
    target, options = feedback.TARGETS[benchmark]
    args = ("f(my,opp) takes prior choice lists, oldest first" if benchmark=="rhs"
            else "f(view) takes one seat dict")
    return (
        f"For recurring decisions, test short rules for {target} ({'/'.join(map(str,options))}) "
        "in one Bash call. Use the visible observations. Skip file inspection and data dumps.\n"
        "python -m w <<'PY'\nimport w\n"
        f"# Define your functions here. {args}. Return None if unavailable.\n"
        "w.test({'a':f,'b':g},use='a')\nPY\n"
        "Choose use by name. auto.py saves and runs before later turns. "
        "w.n is the current decision number. Treat results as evidence and return your native action."
    )


def trial_command(command):
    """Recognize explicit operations, including a leading cd. The actual command runs unchanged."""
    match = re.match(r"^(?:cd[ \t]+/work(?:[ \t]+2>/dev/null)?[ \t]*(?:&&|;)[ \t]*)?"
                     r"python3?[ \t]+-m[ \t]+w[ \t]+(promote|trial)(?=[ \t]*(?:$|;|&&|\||2>))", command)
    return match.group(1) if match else None


def annotate(forecast, obj):
    """Group identical vectors, including skipped positions. Never pool their online scores."""
    primary = forecast["primary"]
    names = [primary, *(n for n in forecast["candidates"] if n != primary)]
    groups = {}
    for name in names:
        row = obj["candidates"][name]
        vector = (*row["past"], row["value"])
        groups.setdefault(vector, []).append(name)
    forecast["groups"] = list(groups.values())
    hints = obj.get("reversed_args")
    if forecast["benchmark"] == "rhs" and isinstance(hints, list) and len(hints) <= len(names):
        # The guest cannot inject message text. Only known candidate names may appear.
        forecast["reversed_args"] = [name for name in names if name in hints]


def reminder(files, audit, *, retain_trial=False):
    """Keep explicit notes, paused scripts and purposes. Avoid a redundant auto status dump."""
    raw = unified.reminder(files, audit, versioned=True)
    if not raw or not unified.check_ready(files, audit):
        return raw
    info = json.loads(raw)
    for field in ("auto", "version"):
        info.pop(field, None)
    scripts = info.get("scripts", {})
    if retain_trial and parallel.TRIAL in scripts and parallel.ready(files, audit):
        # A failed replacement does not change the ready prior version.
        scripts[parallel.TRIAL] = unified._purpose(files[parallel.TRIAL]) or "ready"
    for name in (unified.AUTO, parallel.TRIAL):
        if name in scripts and scripts[name].endswith(" ok") and not unified._purpose(files[name]):
            scripts.pop(name)
    if not scripts:
        info.pop("scripts", None)
    return json.dumps(info, ensure_ascii=False, separators=(",", ":")) if info else ""


def resolved(stats, pair, review):
    """Prior decisions only. Denominators count completed observations for the exact version."""
    tag = "active" if stats["active_version"] else "old"
    result = (f"t{stats['turn']} {tag} {stats.get('primary','')} predicted {stats['prediction']}, "
              f"observed {stats['observed']}")
    if "choice" in stats:
        result += f", played {stats['choice']} ({stats['payoff']:+d})"
    result += f". Online hits {stats['correct']}/{stats['resolved']}."
    if review:
        result += f" Misses in a row {stats['consecutive_misses']}."
        scores = stats.get("candidate_scores") or {}
        if len(scores)>1:
            result += " Others " + " ".join(f"{n}={v['correct']}/{v['resolved']}" for n,v in scores.items()
                                            if n != stats.get("primary"))
    if pair:
        result += (f"\nPaired online only: {pair['active']} {pair['active_hits']}/{pair['n']} vs "
                   f"trial {pair['trial']} {pair['trial_hits']}/{pair['n']} "
                   f"(fixed {pair['fixes']}, broke {pair['breaks']}).")
    return result


def describe(f, *, expanded, active=None):
    """State actual forecasts. A lack of evidence is different from observed failures."""
    name = f["primary"]
    item = f["candidates"][name]
    role = "trial" if active else "active"

    def fit(row):
        n = row["fit_total"]
        return f"{row['fit_correct']}/{n}" + (" (few)" if n < 3 else "") if n else "no samples"

    parts = [f"{role} {name}={f['value']} | past fit {fit(item)}"]
    if active:
        same = f["primary_fit"] == active["primary_fit"] and f["value"] == active["value"]
        if same:
            parts.append(f"Same outputs as active {active['primary']} on all tested views.")
        elif expanded:
            delta = f["revision"]
            parts.append(f"vs active {active['primary']}={active['value']}: "
                         f"+{delta['gains']} fixes -{delta['losses']} breaks on {delta['overlap']} shared past views")
    if f.get("reversed_args"):
        parts.append("Check " + ",".join(f["reversed_args"]) + ": named (opp,my), called (my,opp).")
    grouped = f["groups"]
    if len(grouped)<len(f["candidates"]):
        parts.append("Same tested outputs: " + " ".join("=".join(g) for g in grouped if len(g)>1))
    if expanded and len(grouped)>1:
        parts.append(f"Alternatives | fit | fixed/broke/shared vs {name}")
        for group in grouped[1:]:
            alternative = group[0]
            row = f["candidates"][alternative]
            value = row["value"] if row["value"] is not None else "skip"
            parts.append(f"{alternative}={value} | {fit(row)} | {row['gains']}/{row['losses']}/{row['overlap']}")
    return "\n".join(parts)


def receipt(entry, forecast, *, expanded, active=None):
    text = describe(forecast, expanded=expanded, active=active)
    entry["evidence_mode"] = "expanded" if expanded else "brief"
    if entry.get("trial_event")=="promote":
        text = "Adopted. " + text
    # Limit only the preview, including for verbose model prints. Keep the original audit.
    if len(text)>750:
        text = describe(forecast,expanded=False,active=active) + "\nDetails: cat _runs/rules.txt"
        entry["evidence_mode"] = "brief"
    out = entry["stdout"].strip()
    if len(out)>160:
        out = unified._excerpt(out,160,"out")
        preview = {**entry,"stdout":out}
        result = unified.receipt(preview,text,compact=True)
        entry["preview_clipped"] = True
        return result
    return unified.receipt(entry,text,compact=True)


def current_details(ws):
    """Project the latest matching versions for this turn into the ephemeral _runs folder."""
    if not unified.check_ready(ws.files,ws.audit):
        return ""
    def current(field, path):
        if path not in ws.files:
            return None
        version = digest(ws.files[path])
        for e in reversed(ws.audit):
            if e["round"] != ws.round:
                break
            f = e.get(field)
            if (f and e["seat"]==ws.seat and f["version"]==version and f["benchmark"]==ws.forecast_benchmark
                    and f["cursor"]==ws.move_count and f.get("groups")):
                if field=="trial_forecast" and e.get("incumbent_version")!=digest(ws.files[unified.AUTO]):
                    continue
                return f
        return None
    active = current("forecast",unified.AUTO)
    if not active:
        return ""
    parts = [describe(active,expanded=True)]
    if parallel.ready(ws.files,ws.audit):
        trial = current("trial_forecast",parallel.TRIAL)
        if trial:
            parts.append(describe(trial,expanded=True,active=active))
    return "\n".join(parts) + "\n"
