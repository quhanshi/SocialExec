"""V4.5. Validate private action comparisons without simulating or choosing any action."""
import json
import math

from . import feedback, unified
from .paths import digest

SCRIPT = "compare.py"
RUN = "python compare.py"
MARKER = ".socialexec-branches.json"
LIMIT = 6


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
        return ("Your compare.py uses your own assumptions. Update via python -m w compare or rename to stop. "
                "Use fresh evidence, check weak assumptions and submit your native action. "
                "The separate w.test rule interface is optional.")
    choices = "/".join(map(str, feedback.TARGETS[benchmark][1]))
    detail = {
        "ct": "Use offers for YOUR holdings. Use 'end' for immediate termination including accept/withdraw.",
        "hanabi": "Select from w.c['legal_moves']. Consider what the partner might do after each move.",
        "rhs": "Choices are simultaneous. Use the same opponent probabilities for both actions.",
    }[benchmark]
    return (
        "When a response matters, compare 2-6 distinct native actions in one private Bash call. "
        "Supply your estimates from w.c and w.moves. No file inspection needed.\n"
        "python -m w compare <<'PY'\nimport w\n"
        "# Define actions (list of dicts) and outcomes(action) returning {reply: (probability, net_value)}.\n"
        "w.branches(actions, outcomes)\nPY\n"
        f"Replies {choices}. {detail} Probabilities sum to 1 per action. Higher value is better. "
        "compare.py reruns on fresh data. You decide the native action. "
        "For separate rules use python -m w with w.test({'a':f})."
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


def _row(benchmark, item, view):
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
                raise ValueError("Immediate termination needs only the 'end' outcome")
        elif not feedback._valid(benchmark, reply):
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


def validate(raw, entry, files, benchmark, cursor, view):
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
    rows = [_row(benchmark, item, view) for item in obj["rows"]]
    if len({_key(r["action"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate native actions")
    distributions = {tuple(sorted((k, p) for k, p, _ in r["responses"] if p))
                     for r in rows if not r["terminal"]}
    if benchmark == "rhs" and len(distributions) != 1:
        raise ValueError("Simultaneous choices need identical opponent probabilities")
    n = sum(not r["terminal"] for r in rows)
    return dict(benchmark=benchmark, version=obj["version"], cursor=cursor, rows=rows,
                varies_by_action=len(distributions) > 1 if n > 1 else None)


def _name(action):
    if "action_type" in action:
        key = next(k for k in ("card_index", "color", "rank") if k in action)
        return f"{action['action_type']}({action[key]})"
    return _key(action["offer"]) if "offer" in action else str(action["action"])


def render(table):
    lines = ["Your assumptions | reply:p/value | mean [min,max]"]
    for row in table["rows"]:
        outcomes = " ".join(f"{k}:{p:.4g}/{v:.5g}" for k, p, v in row["responses"])
        lines.append(f"{_name(row['action'])} | {outcomes} | {row['expected']:.5g} [{row['low']:.5g},{row['high']:.5g}]")
    if table["varies_by_action"] is False and table["benchmark"] != "rhs":
        lines.append("Same reply probabilities for every nonterminal action.")
    return "\n".join(lines)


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
        table = validate(marker, entry, ws.files, ws.forecast_benchmark, ws.move_count,
                         json.loads(ws._inputs["context.json"]))
        message = render(table)
        if len(message) > 1230:
            raise ValueError("Shorten the comparison to fit the evidence preview")
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        ws.files = before
        entry.update(rolled_back={"changed": entry["changed"], "deleted": entry["deleted"]},
                     changed={}, deleted=[], comparison_paused=bool(scheduled or rerun))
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


def commit(entries, files, submitted):
    """Match only the final parsed action with the latest delivered current table."""
    last = next((e for e in reversed(entries) if _attempted(e)), None)
    if not last or not last.get("result_delivered") or not ready(files, entries):
        return None
    table = last.get("comparison")
    if table is None:
        return None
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
