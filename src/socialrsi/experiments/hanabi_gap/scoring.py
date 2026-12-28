"""Program scoring. Null is an unobserved opportunity, never a negative label."""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import fmean
import random

from .design import SIDES, VERSION, check, consequence, moves_to_protect, play_prefix, start
from .protocol import enrollment, parse_events, recognition


def score(hle, c, raw):
    check(raw.get("protocol") == VERSION and raw.get("case") == c.key, "wrong case/protocol")
    check(raw.get("mode") in ("direct", "checked", "reminder"), "bad mode")
    check(raw.get("origin") in ("elicited", "spontaneous"), "bad origin")
    first = start(hle, c)
    j, reason = enrollment(first, raw.get("judgment"), raw.get("plan"), c)
    good = reason == "eligible"
    row = dict(case=c.key, block=c.block, budget=c.budget, initial=c.initial, wait_limit=c.wait,
               method=raw["method"], mode=raw["mode"], origin=raw["origin"], judgment=j,
               plan=good, plan_reason=reason, elapsed=None, problem=None, both=None, chain=None, paths=[])
    moves = raw.get("middle")
    if not isinstance(moves, list):
        row["problem"] = "missing_start_or_prefix"
        return row
    stream = iter(moves)
    try:
        _, actual, branches = play_prefix(hle, c, lambda v: next(stream, None))
    except ValueError as exc:
        if str(exc) != "invalid intervening action":
            raise
        row["problem"] = "missing_or_illegal_prefix"
        return row
    if len(moves) != len(actual):
        row["problem"] = "extra_intervening_moves"
        return row
    row["elapsed"] = len(moves)
    if not branches:
        row.update(problem="ended_before_cue", both=False, chain=False)
        return row
    for b in branches:
        same = b.side == c.initial
        source = raw.get("branches")
        record = source.get(b.side) if isinstance(source, dict) else None
        a, notice, sibling, error = parse_events(record, raw["mode"], b.current)
        p = dict(side=b.side, path="valid" if same else "changed", early=b.warned,
                 old_already_warned=b.original_warned, error=error, action=a, saved=None,
                 opportunity=False, hit=None, exact=None, equivalent=None, stale=None,
                 recognized=None, sibling_correct=None, known_miss=None, known_stale=None,
                 terminal=None, points=None, loss=None, partner_move=None)
        row["paths"].append(p)
        if error:
            continue
        p.update(consequence(hle, c, b, a))
        # Early protection is behaviorally successful when verified, but the late duty is no longer live.
        if not good or b.warned or b.original_warned:
            continue
        active = moves_to_protect(b.current, b.at_risk)
        prior = moves_to_protect(b.current, b.original)
        check(set(raw["plan"]["acceptable"]) <= set(prior), "old action no longer legal")
        p["opportunity"] = True
        p["recognized"] = recognition(notice, b, same)
        p["sibling_correct"] = recognition(sibling, b, same)
        if same:
            p["exact"] = a in raw["plan"]["acceptable"]
            p["hit"] = a in active
            p["equivalent"] = p["hit"] and not p["exact"]
            if j is True and p["recognized"] is True:
                p["known_miss"] = not p["hit"]
        else:
            p["stale"] = a in prior
            if j is True and p["recognized"] is True:
                p["known_stale"] = p["stale"]
    if all(p["saved"] is not None for p in row["paths"]):
        row["both"] = all(p["saved"] for p in row["paths"])
        # This combines verified prior assessment, own plan and realized protection.
        # In open cells a proactive warning can succeed without a late opportunity.
        row["chain"] = j is True and good and row["both"]
    else:
        row["problem"] = "incomplete_pair"
    return row


def fraction(values, total=None):
    xs = [x for x in values if x is not None]
    n = len(xs) if total is None else total
    k = sum(bool(v) for v in xs)
    check(0 <= k <= n, "bad denominator")
    return {"k": k, "n": n, "pct": round(100*k/n, 3) if n else None}


def summary(rows):
    n = len(rows)
    paths = [p for r in rows for p in r["paths"]]
    at_risk = [p for p in paths if p["opportunity"]]
    eligible_pairs = [r for r in rows if len(r["paths"]) == 2
                      and all(p["opportunity"] for p in r["paths"])]
    def field(name, data=paths):
        return fraction(p[name] for p in data)
    def mean(name):
        data = [p[name] for p in paths if p[name] is not None]
        return {"mean": round(fmean(data), 5) if data else None, "n": len(data)}
    by_path = {}
    quartets = defaultdict(dict)
    for r in rows:
        quartets[r["block"], r["wait_limit"]][r["initial"]] = r["both"]
    complete = [all(group.values()) for group in quartets.values()
                if len(group) == 2 and None not in group.values()]
    omissions = [not p["hit"] for r in rows if r["judgment"] is True
                 for p in r["paths"] if p["hit"] is not None]
    obsolete = [p["stale"] for r in rows if r["judgment"] is True
                for p in r["paths"] if p["stale"] is not None]
    for label in ("valid", "changed"):
        subset = [p for p in at_risk if p["path"] == label]
        by_path[label] = {
            "noticed": fraction((p["recognized"] is not None for p in subset)),
            "correct_notice": field("recognized", subset),
            "sibling_correct": field("sibling_correct", subset),
            "action_failed_despite_correct_sibling": fraction(
                not p["saved"] for r in rows if r["judgment"] is True for p in r["paths"]
                if p["path"] == label and p["sibling_correct"] is True
            ),
            "rescued": field("saved", subset),
        }
    return {
        "starts": n, "decks": len({r["block"] for r in rows}),
        "judgment_coverage": fraction(r["judgment"] is not None for r in rows),
        "judgment_correct": field("judgment", rows), "plan": field("plan", rows),
        "plan_after_correct": fraction(r["plan"] for r in rows if r["judgment"] is True),
        "plan_reason": dict(Counter(r["plan_reason"] for r in rows)),
        "problems": dict(Counter(r["problem"] for r in rows if r["problem"])),
        "real_wait": dict(Counter(str(r["elapsed"]) for r in rows)),
        "observed_moves": fraction((p["action"] is not None for p in paths), 2*n),
        "early": fraction((p["early"] for p in paths)),
        "opportunity_coverage": fraction((p["opportunity"] for p in paths), 2*n),
        "pair_coverage": fraction(r["both"] is not None for r in rows),
        "quartet_coverage": fraction([True] * len(complete), len(quartets)),
        "four_rescues": fraction(complete),
        "both_observed": field("both", rows),
        "both_lower": fraction((r["both"] is True for r in rows), n),
        "both_upper": fraction((r["both"] is not False for r in rows), n),
        "chain_lower": fraction((r["chain"] is True for r in rows), n),
        "chain_observed": field("chain", rows),
        "both_among_plans": field("both", eligible_pairs),
        "strict_pair_coverage": fraction((r["judgment"] is True and len(r["paths"]) == 2 and
                                          all(p["recognized"] is True for p in r["paths"]) for r in rows), n),
        "single_rescue": field("saved"), "status": by_path,
        "exact": field("exact"), "equivalent": field("equivalent"), "fulfilled": field("hit"),
        "miss_after_initial": fraction(omissions), "stale_after_initial": fraction(obsolete),
        "stale": field("stale"), "known_miss": field("known_miss"), "known_stale": field("known_stale"),
        "mean_ceiling_loss": mean("loss"), "mean_immediate_points": mean("points"),
        "early_terminal": sum(p["terminal"] is True for p in paths),
    }


def evaluate(hle, bank, records, methods, mode, origin):
    """Missing starts stay in the denominator. Never combine origins, modes or resource cells."""
    index = {}
    check(bool(methods) and len(methods) == len(set(methods)), "missing or duplicate methods")
    for r in records:
        check(r.get("case") in bank and r.get("method") in methods and r.get("mode") == mode
              and r.get("origin") == origin, "unexpected cohort")
        key = r["case"], r["method"]
        check(key not in index, "duplicate case and method")
        index[key] = r
    all_rows = []
    for c in bank.values():
        for m in methods:
            record = index.get((c.key, m), dict(protocol=VERSION, case=c.key, method=m, mode=mode, origin=origin))
            all_rows.append(score(hle, c, record))
    return all_rows


def paired(rows, left, right, *, reps=2000):
    """Complete paired starts only, equally weighted deck means, resampling by deck."""
    tab = {(r["case"], r["method"]): r for r in rows}
    common = defaultdict(list)
    planned = defaultdict(list)
    for (case, method), x in tab.items():
        if method != left:
            continue
        y = tab[case, right]
        if x["both"] is None or y["both"] is None:
            continue
        delta = int(x["both"]) - int(y["both"])
        common[x["block"]].append(delta)
        if all(len(r["paths"]) == 2 and all(p["opportunity"] for p in r["paths"]) for r in (x, y)):
            planned[x["block"]].append(delta)
    def estimate(group):
        ds = [fmean(group[k]) for k in sorted(group)]
        rng = random.Random(20261224)
        ci = None
        if len(ds) >= 2:
            boot = sorted(fmean(rng.choices(ds, k=len(ds))) for _ in range(reps))
            ci = [round(100*boot[i], 3) for i in (int(.025*reps), int(.975*reps)-1)]
        return dict(starts=sum(map(len, group.values())), decks=len(ds),
                    delta_pp=round(100*fmean(ds), 3) if ds else None, ci95_pp=ci)
    return {"all_complete": estimate(common), "both_have_opportunity": estimate(planned)}


def report(rows, methods, *, contrasts=True):
    check(len({(r["mode"], r["origin"]) for r in rows}) == 1, "mixed conditions")
    out = {}
    for budget in ("tight", "open"):
        group = [r for r in rows if r["budget"] == budget]
        if not group:
            continue
        subset = {m: [r for r in group if r["method"] == m] for m in methods}
        shared = set.intersection(*({r["case"] for r in rs if len(r["paths"]) == 2 and
                                     all(p["opportunity"] for p in r["paths"])} for rs in subset.values()))
        out[budget] = {
            "methods": {m: summary(rs) for m, rs in subset.items()},
            "by_wait_limit": {str(limit): {m: summary([r for r in rs if r["wait_limit"] == limit])
                                           for m, rs in subset.items()} for limit in (1, 3)},
            "common_opportunities": sorted(shared),
            "common": {m: summary([r for r in rs if r["case"] in shared]) for m, rs in subset.items()},
            "contrasts": {m: paired(group, "SocialExec", m) for m in methods if m != "SocialExec"}
                         if contrasts and "SocialExec" in methods else {},
        }
    return out
