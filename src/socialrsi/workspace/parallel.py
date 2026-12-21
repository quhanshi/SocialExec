"""V4.2. Keep one incumbent and one proposed program. Never choose an action."""
from . import feedback, unified
from .paths import check_files, digest
from .shell_backend import ShellFiles

TRIAL = "trial.py"
RUN_TRIAL = "python -m w trial"
PROMOTE = "python -m w promote"


def instruction(benchmark):
    name, options = feedback.TARGETS[benchmark]
    args = ("f(my,opp) receives prior choice lists, oldest first." if benchmark == "rhs"
            else "f(view) receives the seat context dict.")
    return (
        f" Test your own competing hypotheses for the next {name} ({'/'.join(map(str, options))}). "
        "One Bash call saves, tests and schedules a self-contained program:\n"
        "python -m w <<'PY'\nimport w\n# define your functions here\n"
        "w.test({'a': f, 'b': g}, use='a')\nPY\n"
        f"{args} Use only arguments. Return None for missing history. Give 1-10 functions once. "
        "No data dumps. The first program is active. Revisions (including python -m w use NAME) "
        "become trial.py alongside it. Both predict before feedback. Compare online results separately "
        "from past fit. One miss can be noise. To adopt a trial run python -m w promote alone. "
        "To discard it run rm trial.py. Rename auto.py to stop. You decide the action."
    )


def ready(files, audit):
    """Only the last successfully staged, unmodified pair can run on new inputs."""
    if TRIAL not in files or not unified.check_ready(files, audit):
        return False
    for e in reversed(audit):
        if e.get("trial_event") in ("stage", "repeat"):
            return (e["trial_forecast"]["version"] == digest(files[TRIAL])
                    and e["incumbent_version"] == digest(files[unified.AUTO]))
        if e.get("trial_event") in ("promote", "paused") or any(
                path in e["changed"] or path in e["deleted"] for path in (TRIAL, unified.AUTO)):
            return False
    return False


def _restore(ws, before, entry, event):
    # Proposals cannot mutate any incumbent files or notes. Their logs remain in the audit.
    entry.update(changed={}, deleted=[], trial_event=event, script=TRIAL)
    entry.pop("forecast_attempted", None)
    entry.pop("forecast", None)
    ws.files = before


def intercept(ws, before, prior, scheduled, label):
    """Called only after the normal untrusted marker and file version checks."""
    e = ws.audit[-1]
    command = e["command"].strip()
    trial_run = command in (RUN_TRIAL, "python3 -m w trial")
    promote = command in (PROMOTE, "python3 -m w promote")
    if ws.reuse_first:
        from . import lean
        operation = lean.trial_command(command)
        trial_run, promote = operation == "trial", operation == "promote"
    proposal = e.get("forecast")
    auto = unified.AUTO
    changing = auto in e["changed"]
    active = (prior and auto in before and prior["version"] == digest(before[auto])
              and prior["benchmark"] == ws.forecast_benchmark and prior["cursor"] == ws.move_count)
    if promote or trial_run:
        valid = (proposal and active and ready(before, ws.audit[:-1])
                 and proposal["version"] == digest(before[TRIAL]) and changing)
        if not valid or (promote and TRIAL in ws.files):
            _restore(ws, before, e, "paused" if trial_run else "rejected")
            unified.track_check(before, ws.audit, scheduled=scheduled)
            if promote and ws.reuse_first:
                return unified.receipt(e, "Not adopted. Active retained. Use python -m w promote alone. "
                                       "It already runs the trial.", compact=True)
            return unified.receipt(e, "Trial unavailable or failed. Active program retained. " + label[:160])
        if promote:
            e["trial_event"] = "promote"
            return None  # normal primary registration, with its own new version
    if not active or not changing or (scheduled and not trial_run):
        return None
    if not proposal:
        _restore(ws, before, e, "rejected")
        unified.track_check(before, ws.audit, scheduled=scheduled)
        return unified.receipt(e, "No valid trial. Active program retained. " + label[:160], compact=True)
    source = ws.files[auto]
    _restore(ws, before, e, "repeat" if trial_run else "stage")
    staged = ShellFiles(before)
    staged[TRIAL] = source
    try:
        check_files(staged, max_files=480, max_bytes=12*1024*1024)
    except ValueError:
        e["trial_event"] = "rejected"
        unified.track_check(before, ws.audit, scheduled=scheduled)
        return unified.receipt(e, "Trial exceeds workspace limit. Active program retained.")
    ws.files = staged
    if before.get(TRIAL) != source:
        e["changed"][TRIAL] = proposal["version"]
    e.update(trial_forecast=proposal, incumbent_version=prior["version"])
    unified.track_check(staged, ws.audit, scheduled=scheduled)
    if ws.lean_rules:
        from . import lean
        return lean.receipt(e, proposal, expanded=(not scheduled or ws.review_due
                            or proposal["value"] != prior["value"]), active=prior)
    title = (f"Active {prior['primary']}={prior['value']} unchanged. "
             f"Trial {proposal['primary']}={proposal['value']}.")
    if trial_run:
        # A short comparison suffices on repeat. Do not replay trial stdout every turn.
        delta = proposal["revision"]
        msg = (title + f" Past fit vs active: +{delta['gains']}/-{delta['losses']} "
               f"on {delta['overlap']} shared views.")
        e["preview_clipped"] = bool(e["stdout"])
        return msg
    # The full receipt is for the trial's own candidates. Keep the active role explicit.
    details = label.replace(" primary ", " trial ", 1).replace("Change vs first test", "Trial vs active")
    details = details.replace("vs primary", "vs trial").replace("Primary fit misses", "Trial fit misses")
    return unified.receipt(e, title + "\n" + details, compact=True)


def commit(entries, files, incumbent):
    """One fully delivered trial per decision, paired to the final active version."""
    if not incumbent or not ready(files, entries):
        return None
    e = next((x for x in reversed(entries) if x.get("trial_forecast")), None)
    if not e or not e.get("result_delivered") or e["incumbent_version"] != incumbent["version"]:
        return None
    f = e["trial_forecast"]
    if f["cursor"] != incumbent["cursor"] or f["benchmark"] != incumbent["benchmark"]:
        return None
    e["trial_committed"] = True
    return f


def summarize(audit, files, benchmark, moves, seat):
    """Use only revealed *paired* predictions, keyed by both versions and names."""
    if not ready(files, audit):
        return {}
    active, trial = {}, {}
    for e in audit:
        if e["seat"] != seat or not e.get("result_delivered"):
            continue
        for flag, field, dest in (("forecast_committed", "forecast", active),
                                  ("trial_committed", "trial_forecast", trial)):
            if not e.get(flag):
                continue
            f = e[field]
            if f["benchmark"] == benchmark:
                dest[e["round"], f["cursor"]] = f
    versions = (digest(files[unified.AUTO]), digest(files[TRIAL]))
    history = {}
    names = None
    for key in sorted(active.keys() & trial.keys(), reverse=True):
        a,b = active[key],trial[key]
        if versions != (a["version"],b["version"]):
            continue
        pair = a["primary"],b["primary"]
        if names is None:
            names = pair
        if pair != names or key[1] in history:
            continue
        observed = feedback.revealed(benchmark, moves, key[1], seat)
        if observed is not None:
            history[key[1]] = (key[0], a["value"], b["value"], observed)
    if not history:
        return {}
    t,x,y,z = next(iter(history.values()))
    return dict(active=names[0], trial=names[1], n=len(history),
                active_version=versions[0], trial_version=versions[1],
                active_hits=sum(a == v for _,a,_,v in history.values()),
                trial_hits=sum(b == v for _,_,b,v in history.values()),
                fixes=sum(a != v and b == v for _,a,b,v in history.values()),
                breaks=sum(a == v and b != v for _,a,b,v in history.values()),
                last_turn=t, active_prediction=x, trial_prediction=y, observed=z)


def render(stats):
    return (f"Paired online only: active {stats['active']} {stats['active_hits']}/{stats['n']}, "
            f"trial {stats['trial']} {stats['trial_hits']}/{stats['n']}. "
            f"Trial fixed {stats['fixes']}, broke {stats['breaks']}. "
            f"t{stats['last_turn']} active={stats['active_prediction']} trial={stats['trial_prediction']} "
            f"observed={stats['observed']}.")
