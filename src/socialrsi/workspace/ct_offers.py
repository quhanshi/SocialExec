"""CT evidence from the current seat projection and its public negotiation history only."""
from collections import Counter
from math import fsum

from . import domain

PREVIEW_ROWS = 8
PREVIEW_VARIANTS = ("nearest", "distance", "small")
OFFER_PAGE = 128
DOMAIN_TOOL = domain._tool(
    domain.TOOLS["ct"]["description"] + " Or use offers_from=0 for up to 128 priced proposals "
    "[your holding, net if accepted, chips changed, prior counter count].",
    **domain.TOOLS["ct"]["input_schema"]["properties"], offers_from=domain._integer(0, 9999))


def domain_query(view, data, args):
    """Expose the same proposal rows as w.offers without requiring code."""
    if type(args) is not dict or "offers_from" not in args:
        return domain.query("ct", view, args)
    start = args["offers_from"]
    if set(args) != {"offers_from"} or not domain._validate(start, DOMAIN_TOOL["input_schema"]["properties"]["offers_from"]):
        raise ValueError("Use offers_from alone with an integer from 0 to 9999.")
    rows = data["proposals"]
    return {"count": len(rows), "offset": start, "proposals": rows[start:start + OFFER_PAGE]}


def missing_comparison(entry):
    """Fixed hints only. Guest output cannot supply instructions or authorize a table."""
    if entry["timed_out"] or entry["truncated"] or entry["warning"]:
        return None
    if entry["exit_code"] == 0 and entry["stdout"].strip():
        return ("For printing use python - with stdin. To install compare.py, "
                "define outcomes(action) and finish with w.branches(actions, outcomes).")
    error = entry["stderr"].rstrip()
    if (entry["exit_code"] and "scenarios = outcomes(deepcopy(action))" in error
            and error.endswith(("TypeError: 'dict' object is not callable", "TypeError: 'list' object is not callable"))):
        return ("w.branches(actions, outcomes) needs a function. Write def outcomes(action): ... "
                "returning one reply dict. Actions use {'action': ...}.")
    return None


def instruction(reusing, view):
    rules = "Use {'end': (1, net)} when your own action ends play (accept/withdraw). "
    if view["actions_elapsed"]+1 == view["max_actions"]:
        rules = "Every action ends play now. Use {'end': (1, net)}. "
    else:
        rules += ("For an offer use their replies {'accept': (p, net), 'withdraw': (q, net), "
                  "'propose': (1-p-q, continuation_net)}. Use your probabilities. ")
    return (
        "You decide the native action. You may answer directly. w.offers lists [your holding, "
        "net if accepted, chips changed from incoming or initial, prior counter count]. "
        "Inspect farther offers as needed. Judge replies yourself. "
        + ("Check the rerun. Rename compare.py to stop. " if reusing else "")
        + "To compare, define 2-6 distinct native action dicts and outcomes(action) in one Bash call. "
        + rules + "Rules verify terminal scores. compare.py reruns next turn.\n"
        "python -m w compare <<'PY'\nimport w\n# define actions and outcomes here\nw.branches(actions, outcomes)\nPY"
    )


def catalogue(view, moves, seat):
    """Price canonical proposals in lexicographic order, including all elapsed action fees."""
    n, end = view["actions_elapsed"], view["max_actions"]
    if len(moves) != n or not 0 <= n < end:
        raise ValueError("CT offer evidence requires the exact visible history")
    own = view["own_initial_chips"]
    incoming = view["incoming_offer_for_me"] if view["can_accept"] else None
    origin = incoming if incoming is not None else own
    fee = view["rules"]["action_cost"]
    countered = Counter(tuple(a["offer_for_actor"]) for a,b in zip(moves,moves[1:])
                        if a["player"] == seat and b["player"] != seat
                        and a["action"] == b["action"] == "propose")
    fees = (n+1)*fee
    result = dict(accept=None, withdraw=-fees, decline=-(fees+fee), expires=n+2 >= end,
                  can_reply=n+2 <= end, proposals=[], anchor="incoming" if incoming is not None else "initial")
    offset = 0
    while True:
        page = domain.query("ct", view, {"offset":offset})
        for holding, utility in page["holdings_and_utility"]:
            vec = list(holding)
            gain = utility - view["own_initial_utility"]
            if vec == incoming:
                result["accept"] = gain-fees
            elif vec != own and result["can_reply"]:
                distance = sum(abs(x-y) for x,y in zip(vec,origin,strict=True))
                result["proposals"].append([vec, gain-fees-fee, distance, countered[tuple(vec)]])
        offset += len(page["holdings_and_utility"])
        if offset >= page["count"]:
            break
        if not page["holdings_and_utility"]:
            raise ValueError("Incomplete CT allocation page")
    if incoming is not None and result["accept"] is None:
        raise ValueError("Incoming CT allocation outside pool")
    result["countered"] = [[list(vec),count] for vec,count in countered.items()]
    return result


def preview(data, *, include_small=False, variant="nearest"):
    """Vary only highlighted proposals, keeping the full catalogue available.

    Both extensions add the same number of rows for each view and use the same
    caption. include_small preserves the earlier diagnostic and its wording.
    """
    if variant not in PREVIEW_VARIANTS or (include_small and variant != "nearest"):
        raise ValueError("Use a single CT preview variant: nearest, distance or small.")
    positive = [row for row in data["proposals"] if row[1] > 0]
    distance = min((r[2] for r in positive), default=None)
    near = [r for r in positive if r[2] == distance]
    shown = near[:PREVIEW_ROWS]
    header = f"Private CT calculation. Own net incl all fees. Withdraw {data['withdraw']}."
    if data["accept"] is not None:
        header += f" Accept {data['accept']}."
    lines = [header]
    if not data["can_reply"]:
        lines.append(f"Last action. A new proposal times out at {data['withdraw']}.")
    else:
        lines.append(f"If they withdraw {data['decline']}. If accepted, {len(positive)}/{len(data['proposals'])} "
                     "proposals pay above zero.")
        if shown:
            lines.append(f"Nearest such proposals by chips changed from {data['anchor']} ({distance}), "
                         f"showing {len(shown)}/{len(near)}. Your holdings and net IF accepted")
            lines.append(" | ".join(f"{_vec(vec)} {net:+}" for vec,net,_,_ in shown))
    if data["countered"]:
        lines.append("Your exact offers previously countered (counts only) " +
                     " | ".join(f"{_vec(vec)} x{count}" for vec,count in data["countered"][-3:]))
    if (include_small or variant != "nearest") and positive and len(shown) < PREVIEW_ROWS:
        smallest = min(sum(r[0]) for r in positive)
        remaining = sorted((r for r in positive if r not in shown), key=lambda r: (r[2], r[0]))
        extra = [r for r in remaining if sum(r[0]) == smallest][:PREVIEW_ROWS-len(shown)]
        if variant == "distance":
            extra = remaining[:len(extra)]
        if extra:
            label = f" with the fewest chips for you ({smallest})" if include_small else ""
            lines.append(f"Other positive-if-accepted proposals{label}. Your holdings and net IF accepted")
            lines.append(" | ".join(f"{_vec(vec)} {net:+}" for vec,net,_,_ in extra))
            shown = shown + extra
    return dict(text="\n".join(lines), total=len(data["proposals"]), positive=len(positive),
                distance=distance, near_count=len(near), shown=shown, countered=data["countered"],
                withdraw=data["withdraw"], accept=data["accept"],
                **({"variant": variant} if variant != "nearest" else {}))


def _vec(vec):
    return "["+",".join(map(str,vec))+"]"


def reconcile(table, data, prior):
    """Keep probability judgments and open-continuation values. Correct only rule-determined payoffs."""
    prices = {tuple(vec):net for vec,net,_,_ in data["proposals"]}
    counts = {tuple(vec):n for vec,n in data["countered"]}
    same, repeats, changed = [], [], []
    previous = [] if prior is None or prior["cursor"] >= table["cursor"] else prior["rows"]
    for i,row in enumerate(table["rows"],1):
        action = row["action"]
        kind = action["action"]
        if kind == "propose" and not row["terminal"]:
            vec = tuple(action["offer"])
            exact = {"accept":prices[vec], "withdraw":data["decline"]}
            if data["expires"]:
                exact["propose"] = data["decline"]
            if vec in counts:
                repeats.append(i)
            for old in previous:
                if old["action"] == action and _probabilities(old) == _probabilities(row):
                    same.append(i)
        else:
            exact = {"end":data["accept"] if kind=="accept" else data["withdraw"]}
        resolved = []
        for reply,p,value in row["responses"]:
            net = exact.get(reply,value)
            if value != net:
                changed.append(dict(row=i,reply=reply,stated=value,net=net))
            resolved.append([reply,p,net])
        row.update(responses=resolved, low=min(x[2] for x in resolved), high=max(x[2] for x in resolved),
                   expected=fsum(p*v for _,p,v in resolved)/fsum(p for _,p,_ in resolved))
    # A fee change is not a revised belief. Report unchanged probabilities separately.
    table.pop("unchanged",None)
    table["ct_checks"] = dict(corrections=changed, same_probabilities=same, countered=repeats)


def _probabilities(row):
    return {k:p for k,p,_ in row["responses"] if p}


def receipt(table):
    """Bound the evidence independently of the model's number formatting."""
    checks = table["ct_checks"]
    lines = ["Action | reply:your probability/net | mean. Rules fix terminal payoffs "
             f"({len(checks['corrections'])} corrected). Open continuations use your values."]
    for i,row in enumerate(table["rows"],1):
        action = row["action"]
        name = _vec(action["offer"]) if "offer" in action else action["action"]
        replies = " ".join(f"{k}:{p:.4g}/{v:.5g}" for k,p,v in row["responses"])
        lines.append(f"{i} {name} | {replies} | {row['expected']:.5g}")
    if checks["countered"]:
        lines.append(f"Previously countered rows {checks['countered']}.")
    if checks["same_probabilities"]:
        lines.append(f"Unchanged reply probabilities vs last turn on rows {checks['same_probabilities']}.")
    if table.get("expired"):
        lines.append(f"Skipped {len(table['expired'])} invalidated prior actions.")
    if table["varies_by_action"] is False:
        lines.append("Identical reply probabilities across proposals.")
    return "\n".join(lines)
