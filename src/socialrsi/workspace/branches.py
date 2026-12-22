"""V4.5. Validate private action comparisons without simulating or choosing any action."""
from collections import Counter
import json
import math

from . import feedback, unified
from .paths import digest

SCRIPT = "compare.py"
RUN = "python compare.py"
MARKER = ".socialexec-branches.json"
LIMIT = 6
PREVIEW = 1230  # Leave space for JSON escaping and the shared tool envelope.


def ready(files, audit):
    """Only rerun the latest successful version. Scheduled failures pause that version."""
    if SCRIPT not in files:
        return False
    for row in reversed(audit):
        if row.get("comparison_paused") or SCRIPT in row["deleted"]:
            return False
        if row.get("comparison"):
            return row["comparison"]["version"] == digest(files[SCRIPT])
        if SCRIPT in row["changed"]:
            return False
    return False


def instruction(benchmark, ws):
    if ready(ws.files, ws.audit):
        return ("Check compare.py estimates against prior replies. Contexts can change. "
                "Replace via python -m w compare, rename to stop, or submit your native action directly. "
                "The separate w.test rule interface is optional.")
    choices = "/".join(map(str, feedback.TARGETS[benchmark][1]))
    detail = {
        "ct": "Use offers for YOUR holdings. Use 'end' for immediate termination including accept/withdraw.",
        "hanabi": "Select from w.c['legal_moves']. Consider what the partner might do after each move.",
        "rhs": "Choices are simultaneous. Use the same opponent probabilities for both actions.",
    }[benchmark]
    return (
        "For a comparison, use one Bash call and finish with w.branches. "
        "Use w.c and w.moves directly. Refresh 2-6 distinct legal action dicts at each run.\n"
        "python -m w compare <<'PY'\nimport w\n"
        "# Define actions and outcomes(action) returning {reply: (probability, net_value)}.\n"
        "w.branches(actions, outcomes)\nPY\n"
        f"Replies {choices}. {detail} Probabilities sum to 1 per action. Higher value is better. "
        "compare.py reruns next turn. Check your estimates against visible reply counts. "
        "For one-off math use python - and print short rows. You decide the native action."
    )


def _key(action):
    return json.dumps(action, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _terminal(benchmark, action, view):
    """Validate canonical public payloads. CT encodes acceptance and exit as chip holdings."""
    if not isinstance(action, dict):
        raise ValueError("Each action must be a native dict")
    kind = action.get("action")
    if benchmark == "hanabi":
        if not any(_key(action) == _key(legal) for legal in view["legal_moves"]):
            raise ValueError("Choose exact entries from w.c['legal_moves']")
        return False
    if benchmark == "rhs":
        if set(action) != {"action"} or type(kind) is not int or kind not in (0, 1):
            raise ValueError("Use native binary action dicts")
        return False
    if benchmark != "ct":
        raise ValueError("Unknown task")
    if set(action) == {"action"} and (kind == "withdraw" or (kind == "accept" and view["can_accept"])):
        return True
    offer = action.get("offer")
    if (kind != "propose" or set(action) != {"action", "offer"} or not isinstance(offer, list)
            or len(offer) != 5 or any(type(x) is not int or x < 0 or x > n
                                      for x, n in zip(offer, view["total_chip_pool"], strict=True))):
        raise ValueError("Use a legal CT action with your own holdings")
    if offer == view["own_initial_chips"] or offer == view["incoming_offer_for_me"]:
        raise ValueError("Represent an initial/incoming allocation as withdraw/accept")
    return view["actions_elapsed"] + 1 >= view["max_actions"]


def _row(benchmark, item, view, *, guided_row=None):
    if not isinstance(item, dict) or set(item) != {"action", "responses"}:
        raise ValueError("Expected an action and its responses")
    terminal = _terminal(benchmark, item["action"], view)
    responses = item["responses"]
    if not isinstance(responses, list) or not 1 <= len(responses) <= 4:
        raise ValueError("Give 1-4 distinct responses")
    seen = set()
    for reply, prob, value in responses:
        if terminal:
            if reply != "end":
                if guided_row is not None:
                    raise ValueError(f"Row {guided_row} ends immediately. Return {{'end': (1, net)}} for it. "
                                     "Revise via python -m w compare.")
                raise ValueError("Immediate termination needs only the 'end' outcome")
        elif not feedback._valid(benchmark, reply):
            if guided_row is not None:
                raise ValueError(f"Row {guided_row} is a proposal. Use accept, withdraw or propose for their reply. "
                                 "Only an immediate terminal action uses end. Redo python -m w compare.")
            raise ValueError("Unexpected reply type")
        if reply in seen:
            raise ValueError("List each reply only once")
        seen.add(reply)
        if (type(prob) not in (int, float) or not 0 <= prob <= 1 or
                type(value) not in (int, float) or not -1e9 <= value <= 1e9):
            raise ValueError("Use probabilities in [0,1] and finite numeric utilities within +/-1e9")
    mass = math.fsum(p for _, p, _ in responses)
    if abs(mass - 1) > 1e-8:
        raise ValueError("Probabilities must sum to one for each action")
    # Preserve explicit zero-probability stress cases in the range, without counting them in the mean.
    mean = math.fsum(p * u for _, p, u in responses) / mass
    values = [v for _, _, v in responses]
    return dict(action=item["action"], responses=responses, expected=mean, low=min(values), high=max(values),
                terminal=terminal)


def validate(raw, entry, files, benchmark, cursor, view, *, prior=None, ct_reply_guide=False):
    """Recompute summaries on the host from numeric data only. Never trust guest aggregates."""
    if not raw or len(raw) > 16384 or SCRIPT not in files or not unified._complete(entry):
        raise ValueError("Run a complete compare.py with one w.branches call")
    obj = json.loads(raw)
    if (not isinstance(obj, dict) or set(obj) != {"version", "round", "rows"}
            or obj["version"] != digest(files[SCRIPT]) or type(obj["round"]) is not int
            or obj["round"] != entry["round"]):
        raise ValueError("Check compare.py version and turn")
    if not isinstance(obj["rows"], list) or not 2 <= len(obj["rows"]) <= LIMIT:
        raise ValueError("Compare 2-6 distinct legal actions")
    if len({_key(r["action"]) for r in obj["rows"]}) != len(obj["rows"]):
        raise ValueError("Duplicate native actions")
    # Dropping an action is safe only on an automatic rerun of the exact same program,
    # and only if this was a validated legal action at its preceding decision.
    previous = {}
    if (entry.get("scheduled_check") and prior and prior["version"] == obj["version"]
            and prior["benchmark"] == benchmark and prior["cursor"] < cursor):
        previous = {_key(r["action"]): r for r in prior["rows"]}
    rows, expired = [], []
    for number,item in enumerate(obj["rows"],1):
        key = _key(item["action"])
        if key in previous and set(item) == {"action", "responses"}:
            try:
                _terminal(benchmark, item["action"], view)
            except ValueError:
                expired.append(item["action"])
                continue
        rows.append(_row(benchmark, item, view, guided_row=number if benchmark=="ct" and ct_reply_guide else None))
    if len(rows) < 2:
        raise ValueError("Fewer than two legal actions remain. Refresh candidates from w.c")
    distributions = {tuple(sorted((k, p) for k, p, _ in r["responses"] if p))
                     for r in rows if not r["terminal"]}
    if benchmark == "rhs" and len(distributions) != 1:
        raise ValueError("Simultaneous choices need identical opponent probabilities")
    n = sum(not r["terminal"] for r in rows)
    table = dict(benchmark=benchmark, version=obj["version"], cursor=cursor, rows=rows,
                 varies_by_action=len(distributions) > 1 if n > 1 else None)
    if expired:
        table["expired"] = expired
    if previous:
        table["unchanged"] = sum(previous.get(_key(r["action"]), {}).get("responses") == r["responses"]
                                 for r in rows)
    return table


def history(table, seat, moves):
    """Count immediate public responses to the same action type, at or before this decision."""
    game = table["benchmark"]
    if game == "rhs":  # The opposing choice is simultaneous.
        return []
    field = "action" if game == "ct" else "action_type"
    kinds = {r["action"][field] for r in table["rows"] if not r["terminal"]}
    past = moves[:table["cursor"]]
    counts = {kind: Counter() for kind in sorted(kinds)}
    misses = Counter()
    for i, first in enumerate(past[:-1]):
        if first["player"] != seat:
            continue
        action = first if game == "ct" else first["move"]
        kind = action[field]
        if kind not in counts:
            continue
        reply = feedback.revealed(game, past, i, seat)
        if reply is not None and feedback._valid(game, reply):
            counts[kind][reply] += 1
            if game == "hanabi" and reply == "PLAY" and past[i+1].get("misfire"):
                misses[kind] += 1
    return [dict(kind=k, counts=dict(v), n=sum(v.values()), misfires=misses[k]) for k, v in counts.items() if v]


def _name(action):
    if "action_type" in action:
        key = next(k for k in ("card_index", "color", "rank") if k in action)
        return f"{action['action_type']}({action[key]})"
    return _key(action["offer"]) if "offer" in action else str(action["action"])


def stress(table):
    """Reweight stated utilities by past response counts of the same action type.

    No new priors, extrapolation to other action types, or imputation of utilities.
    The original probabilities and scores remain the only registered forecasts.
    """
    # Simultaneous RHS choices are not reactions. In a live CT negotiation all
    # earlier replies necessarily continued play, so terminal replies are censored.
    if table["benchmark"] in ("rhs", "ct"):
        return []
    prior = {h["kind"]: h for h in table.get("history", [])}
    result = []
    for i, row in enumerate(table["rows"]):
        action = row["action"]
        observed = prior.get(action.get("action_type", action.get("action")))
        if row["terminal"] or not observed:
            continue
        utilities = {k: u for k, _, u in row["responses"]}
        missing = sorted(observed["counts"].keys() - utilities.keys())
        value = None if missing else math.fsum(
            count * utilities[reply] for reply, count in observed["counts"].items()
        ) / observed["n"]
        result.append(dict(index=i, n=observed["n"], mean=value, missing=missing))
    return result


def stress_text(table):
    display = table.get("stress_display", "full")
    if not table.get("stress") or display == "omitted":
        return ""
    if display == "compact":
        cells = ["terminal" if row["terminal"] else "no history" for row in table["rows"]]
        for case in table["stress"]:
            cells[case["index"]] = "missing value" if case["mean"] is None else f"{case['mean']:.5g}"
        return "If prior reply frequencies recur, means in row order | " + " | ".join(cells)
    lines = ["Sensitivity only. If the prior reply mix for each action type recurs, mean changes:"]
    for case in table["stress"]:
        row = table["rows"][case["index"]]
        estimate = "unknown (missing value)" if case["mean"] is None else f"{case['mean']:.5g}"
        lines.append(f"{_name(row['action'])} {row['expected']:.5g} -> {estimate}")
    if len(table["stress"]) < sum(not r["terminal"] for r in table["rows"]):
        lines.append("No matching history for other action types.")
    return "\n".join(lines)


def render(table):
    if "ct_checks" in table:
        from . import ct_offers
        return ct_offers.receipt(table)
    lines = ["Your assumptions | reply:p/value | mean [min,max]"]
    for row in table["rows"]:
        outcomes = " ".join(f"{k}:{p:.4g}/{v:.5g}" for k, p, v in row["responses"])
        lines.append(f"{_name(row['action'])} | {outcomes} | {row['expected']:.5g} [{row['low']:.5g},{row['high']:.5g}]")
    if table["varies_by_action"] is False and table["benchmark"] != "rhs":
        lines.append("Same reply probabilities for every nonterminal action.")
    if table.get("expired"):
        lines.append("No longer legal, skipped " + ", ".join(map(_name, table["expired"])))
    if table.get("unchanged"):
        lines.append(f"Unchanged assumptions for {table['unchanged']} repeated actions.")
    if table.get("history"):
        if table["benchmark"] == "ct" and "stress" in table:
            lines.append("Only counteroffers keep talks open. No acceptance rate.")
        else:
            lines.append("Observed replies by prior action type (contexts may differ)")
        for row in table["history"]:
            counts = " ".join(f"{reply}={n}" for reply, n in row["counts"].items())
            miss = f", misfires={row['misfires']}" if "PLAY" in row["counts"] else ""
            lines.append(f"{row['kind']} n={row['n']} -> {counts}{miss}")
    extra = stress_text(table)
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def preview(table):
    """Keep the entire original comparison if the optional sensitivity text grows too long."""
    message = render(table)
    if table.get("stress"):
        for mode in ("compact", "omitted"):
            if len(message) <= PREVIEW:
                break
            table["stress_display"] = mode
            message = render(table)
    if len(message) > PREVIEW:
        raise ValueError("Shorten the comparison to fit the evidence preview")
    return message


def _attempted(entry):
    return entry.get("comparison") or entry.get("comparison_paused") or SCRIPT in entry["changed"] or SCRIPT in entry["deleted"]


def receipt(ws, before, marker, scheduled, mixed):
    """Comparison installs are atomic and cannot silently replace rule programs or notes."""
    entry = ws.audit[-1]
    command = entry["command"].strip()
    rerun = command in (RUN, "python3 compare.py")
    if marker is None and not rerun and not command.startswith(("python -m w compare", "python3 -m w compare")):
        return None
    try:
        if (mixed or entry["deleted"] or set(entry["changed"]) - {SCRIPT}
                or (scheduled and entry["changed"])):
            raise ValueError("Run compare.py separately without changing other files")
        if scheduled:
            entry["scheduled_check"] = True
        if ws.ct_call_guide and not marker:
            from . import ct_offers
            hint = ct_offers.missing_comparison(entry)
            if hint:
                raise ValueError(hint)
        prior = next((r["comparison"] for r in reversed(ws.audit[:-1]) if r["seat"] == ws.seat and
                      r["round"] == ws.round - 1 and r.get("comparison") and r.get("result_delivered")), None)
        table = validate(marker, entry, ws.files, ws.forecast_benchmark, ws.move_count,
                         json.loads(ws._inputs["context.json"]), prior=prior, ct_reply_guide=ws.ct_reply_guide)
        archive = json.loads(ws._inputs["trials.json"])
        table["history"] = history(table, ws.seat, archive["moves"])
        if ws.ct_offers:
            from . import ct_offers
            ct_offers.reconcile(table, archive["ct_offers"], prior)
        if ws.reply_stress:
            table["stress"] = stress(table)
        message = preview(table)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        ws.files = before
        entry.update(rolled_back={"changed": entry["changed"], "deleted": entry["deleted"]},
                     changed={}, deleted=[], comparison_paused=bool(scheduled or rerun),
                     comparison_error=str(exc)[:150])
        message = "Comparison rejected. " + str(exc)[:150]
        if entry["comparison_paused"]:
            message += " Paused. Repair via python -m w compare."
    else:
        entry.update(comparison=table, script=SCRIPT)
    unified.track_check(ws.files, ws.audit, scheduled=scheduled)
    if "comparison" not in entry:
        return unified.receipt(entry, message, compact=True)
    # Keep the complete comparison visible even after verbose prints. Raw output stays in _runs.
    entry["preview_clipped"] = bool(entry["stdout"].strip() or entry["stderr"].strip())
    return message


def _delivered_entry(entries, files):
    last = next((e for e in reversed(entries) if _attempted(e)), None)
    if not last or not last.get("result_delivered") or not ready(files, entries):
        return None
    return last if last.get("comparison") else None


def delivered_table(entries, files):
    """Expose the latest delivered valid evidence without committing a draft."""
    entry = _delivered_entry(entries, files)
    return entry["comparison"] if entry else None


def commit(entries, files, submitted):
    """Match only the final parsed action with the latest delivered current table."""
    last = _delivered_entry(entries, files)
    if last is None:
        return None
    table = last["comparison"]
    idx = next((i for i, row in enumerate(table["rows"]) if submitted is not None
                and _key(row["action"]) == _key(submitted["payload"])), None)
    if idx is not None:
        last["comparison_committed"] = idx
    return dict(version=table["version"], call=last["call"], selected=idx, count=len(table["rows"]),
                varies_by_action=table["varies_by_action"])


def resolve(entry, benchmark, seat, moves):
    """A receipt can be scored only after the exact action and immediate response have been revealed."""
    idx = entry.get("comparison_committed")
    if idx is None or entry["seat"] != seat or not entry.get("result_delivered"):
        return None
    table = entry["comparison"]
    cursor = table["cursor"]
    if table["benchmark"] != benchmark or cursor >= len(moves):
        return None
    row = table["rows"][idx]
    first = moves[cursor]
    if benchmark == "hanabi":
        actual = first["move"]
    elif benchmark == "ct":
        actual = {"action": first["action"]}
        if first["action"] == "propose":
            actual["offer"] = first["offer_for_actor"]
    else:
        actual = {"action": first["my_choice"]}
    if row["terminal"] or _key(actual) != _key(row["action"]):
        return None
    observed = feedback.revealed(benchmark, moves, cursor, seat)
    if observed is None:
        return None
    probability = next((p for reply, p, _ in row["responses"] if reply == observed), 0)
    return dict(turn=entry["round"], version=table["version"], action=actual, observed=observed,
                probability=probability)


def previous(ws, moves):
    """Only surface feedback from the immediately preceding seat decision, once per turn."""
    for e in reversed(ws.audit):
        if e["round"] != ws.round - 1:
            break
        row = resolve(e, ws.forecast_benchmark, ws.seat, moves)
        if row:
            return row
    return {}


def reminder(row):
    return (f"Previous comparison t{row['turn']} {_name(row['action'])} received {row['observed']} "
            f"(your probability {row['probability']:.4g}).")
