"""V4 host diagnostics over seat-visible events. Never import or run guest programs."""
from collections import Counter

from . import feedback
from .unified import AUTO


def instruction(benchmark):
    name, options = feedback.TARGETS[benchmark]
    args = ("f(my,opp) gets two prior choice lists, oldest first. " if benchmark == "rhs"
            else "f(view) gets one seat context dict. ")
    return (
        f" For a recurring decision, test plausible competing hypotheses about the next {name} "
        f"({'/'.join(map(str, options))}) early. One Bash call saves and tests your Python:\n"
        "python -m w <<'PY'\nimport w\n# define your functions here\n"
        "w.test({'a': f, 'b': g}, use='a')\nPY\n"
        + args + "Use only function arguments. Return None for insufficient history. "
        "Use one w.test with 1-10 functions. Name the rule you rely on. No data dumps or print needed. "
        "The saved program reruns automatically. Fit is retrospective, rules can be correlated. "
        "Before reversing a forecast, check fixes AND new errors on shared views. "
        "Keep, replace, switch with python -m w use NAME, or rename auto.py to stop. You decide the action."
    )


def compare_past(truth, past, main):
    """Only score common, observable replies. Use the same denominator in both directions."""
    gains = losses = overlap = 0
    last_gain = last_loss = None
    for (turn, actual), guess, base in zip(truth, past, main, strict=True):
        if actual is None or guess is None or base is None:
            continue
        overlap += 1
        if guess == actual and base != actual:
            gains += 1
            last_gain = turn
        if guess != actual and base == actual:
            losses += 1
            last_loss = turn
    return dict(overlap=overlap, gains=gains, losses=losses, last_gain=last_gain, last_loss=last_loss)


def bind(obj, rows, entry, benchmark, cursor, trials, prior_rule=None):
    """Require one explicit primary whose value is exactly that candidate's evaluation."""
    primary = obj.get("primary")
    if not (rows and isinstance(primary, str) and primary in rows
            and rows[primary]["value"] == obj["value"] and obj.get("primary_function") is True
            and all("fit_total" in r for r in rows.values())):
        return "Forecast rejected. Select one tested rule by name with w.test(..., use='name')."
    truth = feedback.trial_truth(trials, benchmark, entry["seat"])
    main = obj["candidates"][primary]["past"]
    distribution = Counter()
    for name, row in rows.items():
        if row["value"] is not None:
            distribution[str(row["value"])] += 1
        past = obj["candidates"][name]["past"]
        misses = []
        for (turn, actual), guess in zip(truth, past, strict=True):
            if actual is None or guess is None:
                continue
            if guess != actual:
                misses.append({"turn": turn, "prediction": guess, "observed": actual})
        row.update(exceptions=misses[-2:], **compare_past(truth, past, main))
    forecast = dict(version=obj["version"], value=obj["value"], cursor=cursor, benchmark=benchmark,
                    primary=primary, candidates=rows, primary_function=True, distribution=dict(distribution),
                    primary_fit=main)
    if (prior_rule and prior_rule["cursor"] == cursor and prior_rule["benchmark"] == benchmark
            and prior_rule.get("primary_fit") is not None):
        forecast["revision"] = dict(previous=prior_rule["primary"], value=prior_rule["value"],
                                    **compare_past(truth, main, prior_rule["primary_fit"]))
    entry.update(script=AUTO, forecast=forecast, candidate_preview=True)
    return comparison(forecast, entry["round"])


def comparison(f, turn):
    """Show marginal corrections and regressions only on jointly covered observations."""
    primary = f["primary"]
    count = " ".join(f"{k}={v}" for k, v in f["distribution"].items())
    lines = [f"t{turn} primary {primary} predicts {f['value']} | counts {count}"]
    if rev := f.get("revision"):
        lines.append(f"Change vs first test {rev['previous']}={rev['value']}: "
                     f"would fix {rev['gains']}, break {rev['losses']} on {rev['overlap']} shared past views.")
    lines.append("Rule now | fit (past) | +fix/-break vs primary on shared views")
    rows = f["candidates"]
    for name in [primary, *(k for k in rows if k != primary)]:
        row = rows[name]
        value = row["value"] if row["value"] is not None else "skip"
        s = f"{name} {value} | {row['fit_correct']}/{row['fit_total']}"
        if name != primary:
            s += f" | +{row['gains']}/-{row['losses']} on {row['overlap']}"
            if row["gains"] and not row["losses"]:
                s += f" (fix t{row['last_gain']})"
        lines.append(s)
    misses = f["candidates"][primary]["exceptions"]
    if misses:
        lines.append("Primary fit misses (predicted->observed): " + " ".join(
            f"t{r['turn']} {r['prediction']}->{r['observed']}" for r in misses))
    if len("\n".join(lines)) > 680:
        # Keep every rule and its shared denominator within the normal Bash preview.
        lines = [s.split(" (fix t")[0].replace(" | ", "|").replace(" on ", "/") for s in lines]
        if len("\n".join(lines)) > 720:
            lines = [s for s in lines if not s.startswith("Primary fit misses")]
    return "\n".join(lines)


def resolved(stats, review):
    """Online scores come only from prior delivered registrations of the same version."""
    lines = [feedback.render(stats)]
    if stats.get("primary"):
        scores = stats.get("candidate_scores", {})
        lines.append(f"Registered primary {stats['primary']}. Online hits " + " ".join(
            f"{k}={v['correct']}/{v['resolved']}" for k, v in scores.items()))
        if review:
            matched = [k for k, v in stats["candidates"].items() if v == stats["observed"]]
            lines.append("Last miss. Matched: " + (", ".join(matched) or "none")
                         + ". Check whether a revision generalizes before switching.")
    return "\n".join(lines)
