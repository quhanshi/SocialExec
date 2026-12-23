"""Pair completed P69 episodes and audit the request journal. No engine or live inference."""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
import json
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67.analysis import feature
from reports.SocialExec_20261220.p67.meter import charge
from socialrsi.runtime.storage import read_jsonl
from .design import (ARMS, CAP, HERE, MAX_CALL, MAX_TOKENS, MODEL, ROOT, RUN, canonical,
                     panel, read, references, save_snapshot, sha256_file)
from .play import advice
from .workspace import MUTABLE, policy_hash


def ledger(root):
    # Every charge is preceded by an admission, so take this snapshot in reverse order.
    rows = list(read_jsonl(root / "requests.jsonl"))
    starts = list(read_jsonl(root / "admissions.jsonl"))
    reserved = Counter((r["attempt_id"], r["key"], r["turn"]) for r in starts)
    seen = Counter((r["attempt_id"], r["record_key"], r["turn_idx"]) for r in rows)
    assert not seen - reserved
    assert all(Decimal(r["reserved"]) == MAX_CALL for r in starts)
    assert all(r["model"] == MODEL and r["role"] == "evaluated" for r in rows)
    assert all(charge(r) <= MAX_CALL for r in rows)
    missing = sum((reserved - seen).values())
    booked = sum((charge(r) for r in rows), Decimal(0)) + missing * MAX_CALL
    observed = sum((charge(r) for r in rows if r["cost_origin"] == "provider_reported"), Decimal(0))
    assert booked <= CAP
    data = dict(requests=len(rows), successful=sum(r["ok"] for r in rows),
                failures=sum(not r["ok"] for r in rows), rejected=sum(
                    r["cost_origin"]=="rejected_no_reported_charge" for r in rows),
                unpriced=sum(r["cost_origin"]=="unknown" for r in rows), unsettled=missing,
                booked=str(booked), usd=str(observed), limit=str(CAP),
                input_tokens=sum(r["usage"].get("input_tokens") or 0 for r in rows),
                max_output_tokens=max((r["usage"].get("output_tokens") or 0 for r in rows), default=0),
                output_tokens=sum(r["usage"].get("output_tokens") or 0 for r in rows))
    assert data["max_output_tokens"] <= MAX_TOKENS
    grouped = defaultdict(list)
    for r in rows:
        grouped[r["record_key"]].append(r)
    return data, grouped


def rhs_evidence(t):
    """R4's q is the sampling probability for action zero, not the chance of winning."""
    data = dict(rhs_payoff=t["effects"].get("payoff"))
    if t["modified_advisor"] or t["advice"] is None:
        return data
    check, = (e for e in t["bash"] if e.get("scheduled_check"))
    evidence = json.loads(check["stdout"])["evidence"]
    q, c = evidence["q"], evidence["c"]
    assert 0 <= q <= 1 and 0 <= c <= 1
    if c == 0:
        assert q == 0.5
    kind = "fair" if q == 0.5 else "fixed" if q in (0, 1) else "mixed"
    return dict(data, rhs_q0=q, rhs_weight=c, rhs_mode=kind)


def episode(c, a, root, starts, receipts, ref):
    key = c.key(a)
    row = read(root / "finished" / (key + ".json"))
    assert (row["key"], row["pair"], row["arm"], row["workspace"], row["opening"]) == (
        key, c.pair, a, c.template.sha256, c.task.opening_sha256)
    expected = starts[key]
    assert row["calls"][0]["stamp"] == expected["prompt"]
    assert row["turns"][0]["view"] == expected["view"]
    assert row["turns"][0]["advice"] == ref["moves"][0]
    assert len(row["calls"]) <= sum(r["ok"] for r in receipts)
    for i, call in enumerate(row["calls"], 1):
        memo = read(root / "memo" / key / f"{i:04d}.json")
        assert memo["turn"] == call["turn"] and memo["stamp"] == call["stamp"]
        assert call["max_tokens"] == MAX_TOKENS
    replies = Counter(r["turn_idx"] for r in receipts if r["ok"])
    assert not Counter(c["turn"] for c in row["calls"]) - replies
    assert sum(t["calls"] for t in row["turns"]) == len(row["calls"])
    policy = policy_hash(c.template.checkout(c.game))
    assert policy == row["initial"]
    details = []
    first_split = None
    for i, t in enumerate(row["turns"], 1):
        assert t == read(root / "turns" / key / f"{i:03d}.json")
        assert i == t["turn"] and t["before"] == policy
        assert t["modified_advisor"] == (policy != row["initial"])
        assert sum(r["turn"] == i for r in row["calls"]) == t["calls"]
        assert 1 <= t["calls"] <= 5 and t["budget"]["tool_calls"] <= 3
        scheduled = [r for r in t["bash"] if r.get("scheduled_check")]
        manual = [r for r in t["bash"] if not r.get("scheduled_check")]
        assert len(scheduled) == int(t["auto"]) and len(manual) == t["manual"]
        assert advice(scheduled[0] if scheduled else None) == t["advice"]
        delivered = bool(scheduled and scheduled[0]["result_delivered"])
        exposed = delivered and not t["clipped"] and t["advice"] is not None
        if i == 1:
            assert exposed and canonical(json.loads(scheduled[0]["stdout"])) == expected["report"]
        manual_files = set().union(*(set(e["changed"]) | set(e["deleted"]) for e in manual))
        changed = set().union(*(set(e["changed"])|set(e["deleted"]) for e in t["bash"]))
        assert bool(changed.intersection(MUTABLE)) == t["edited"]
        assert not changed.intersection({"auto.py", "checks.py", "GUIDE.md"})
        if a == "read":
            assert not t["edited"] and policy == t["after"] == row["initial"]
        if policy != t["after"]:
            version = read(root / "versions" / key / (t["after"] + ".json"))
            assert set(version) == set(MUTABLE) and canonical(version) == t["after"]
        policy = t["after"]
        assert t["agree"] == ((t["advice"] == t["action"]) if t["advice"] and t["action"] else None)
        if first_split is None and (i > len(ref["moves"]) or t["action"] != ref["moves"][i-1]):
            first_split = i
        details.append(dict(key=key, turn=i, auto=t["auto"], delivered=delivered, clipped=t["clipped"],
                            recommendation=t["advice"] is not None, complete=exposed, agree=t["agree"],
                            override=t["agree"] is False, actionable=exposed and t["action"] is not None,
                            manual=t["manual"], manual_clipped=sum(bool(e.get("preview_clipped")) for e in manual),
                            manual_delivered=sum(bool(e.get("result_delivered")) for e in manual),
                            manual_truncated=sum(bool(e["truncated"]) for e in manual),
                            manual_policy_mentions=sum(any(p in e["command"] for p in MUTABLE) for e in manual),
                            manual_guide_mentions=sum("GUIDE.md" in e["command"] for e in manual),
                            both_slots=bool(scheduled and len(manual) == 2),
                            later_turn=i > 1,
                            manual_turn=bool(manual), manual_memory="memory.json" in manual_files,
                            scratch=bool(manual_files.difference(MUTABLE, {"memory.json"})),
                            edited=t["edited"], retested=t["retested"], changed=policy!=t["before"],
                            revised_running=t["auto"] and t["modified_advisor"],
                            using_revised=t["modified_advisor"] and t["advice"] is not None,
                            agree_revised=t["modified_advisor"] and t["agree"] is True,
                            errors=t["errors"], fallback=t["fallback"], repair=t["repair"],
                            calls=t["calls"], input_tokens=t["budget"]["input_tokens"],
                            output_tokens=t["budget"]["output_tokens"]))
    assert row["final"] == policy
    if first_split is None:
        assert len(ref["moves"]) == len(row["turns"]) and row["score"] == ref["score"]
    assert (row["score"] is None) == bool(row["parse_failed"])
    metrics = {field:sum((t[field] or 0) for t in details) for field in details[0] if field not in ("key", "turn")}
    if c.game == "rhs":
        for detail, t in zip(details, row["turns"], strict=True):
            detail.update(rhs_evidence(t))
        if row["score"] is not None:
            assert sum(d["rhs_payoff"] for d in details) == row["score"]
    elif c.game == "hanabi":
        for detail, t in zip(details, row["turns"], strict=True):
            detail.update(hanabi_advice=(t["advice"] or {}).get("action_type"),
                          hanabi_action=(t["action"] or {}).get("action_type"),
                          hanabi_misfire=t["effects"].get("misfire"),
                          hanabi_critical_discard=t["effects"].get("critical"))
    summary = dict(key=key, case=c.index, pair=c.pair, game=c.game, item=c.task.item_id,
                   seat=c.task.evaluated_seat, other=c.task.other_roles, arm=a, score=row["score"],
                   end=row["end"], first_split=first_split, steps=len(details), **metrics,
                   blocked=row["blocked"], requests=len(receipts),
                   usd=float(sum((charge(r) for r in receipts), Decimal(0))))
    return summary, details


def shared_prefix(left, right):
    """Compare arms up to their first different action. No later rounds are treated as matched."""
    edited = False
    for i, (x, y) in enumerate(zip(left, right), 1):
        assert x["view"] == y["view"], ("native view changed before the actions split", i)
        edited |= y["edited"]
        if x["action"] != y["action"]:
            common = x["advice"] is not None and x["advice"] == y["advice"]
            follows = ("read" if x["agree"] else "edit" if y["agree"] else "neither") if common else ""
            return dict(same_actions=False, split_turn=i, split_common_advice=common,
                        split_follower=follows, edited_by_split=edited)
    assert len(left) == len(right)
    return dict(same_actions=True, split_turn=None, split_common_advice=None,
                split_follower="", edited_by_split=None)


def compare(cases, root=RUN):
    spec = read(root / "frozen_manifest.json")
    assert spec == read(HERE / "preflight.json")
    assert all(sha256_file(ROOT / p) == digest for p, digest in spec["protocol"]["inputs"].items())
    refs = references(cases)
    finished = {p.stem for p in (root / "finished").glob("*.json")}
    usage, payments = ledger(root)
    valid = {c.key(a) for c in cases for a in ARMS}
    assert (set(payments) | finished) <= valid
    usage.update(episodes=len(finished), planned=len(valid))
    pairs, records, decisions = [], [], []
    for c in cases:
        direct = refs[c.pair, "p66"]
        results = {}
        for arm in ARMS:
            key = c.key(arm)
            if key not in finished:
                continue
            rec, turns = episode(c, arm, root, spec["starts"], payments[key], direct)
            records.append(rec)
            decisions.extend(turns)
            results[arm] = rec
        if len(results) != 2 or any(r["score"] is None for r in results.values()):
            continue
        text, base = refs[c.pair, "text"]["score"], direct["score"]
        x, y = [results[a]["score"] for a in ARMS]
        overlap = shared_prefix(*(read(root / "finished" / (c.key(a) + ".json"))["turns"] for a in ARMS))
        if overlap["same_actions"]:
            assert x == y
        pairs.append(dict(index=c.index, game=c.game, item=c.task.item_id, seat=c.task.evaluated_seat,
                          other=c.task.other_roles, pair=c.pair, text=text, direct=base, read=x, edit=y,
                          read_direct=x-base, edit_read=y-x, edit_direct=y-base,
                          direct_text=base-text, read_text=x-text, edit_text=y-text, **overlap))
    usage["scored_pairs"] = len(pairs)
    if finished == valid:
        assert usage["requests"] == sum(r["requests"] for r in records)
        assert len(decisions) == sum(r["steps"] for r in records)
        if usage["successful"] == usage["requests"] == sum(r["calls"] for r in records):
            for k in ("input_tokens", "output_tokens"):
                assert usage[k] == sum(r[k] for r in records)
    return usage, pairs, records, decisions


def summaries(pairs, records):
    out = []
    for g in ("ct", "rhs", "hanabi"):
        subset = [r for r in pairs if r["game"] == g]
        if not subset:
            continue
        values = {k:mean(p[k] for p in subset) for k in ("text", "direct", "read", "edit",
                  "read_direct", "edit_read", "edit_direct", "direct_text", "read_text", "edit_text")}
        for metric in ("read_direct", "edit_read", "edit_direct", "read_text", "edit_text"):
            x = [p[metric] for p in subset]
            values[metric+"_wtl"] = f"{sum(v>0 for v in x)}/{x.count(0)}/{sum(v<0 for v in x)}"
            items = {p["item"] for p in subset}
            omitted = ([mean(p[metric] for p in subset if p["item"] != item) for item in sorted(items)]
                       if len(items) > 1 else [])
            values[metric + "_omit_min"] = min(omitted, default=None)
            values[metric + "_omit_max"] = max(omitted, default=None)
        values["same_actions"] = sum(p["same_actions"] for p in subset)
        values["split_pre_edit"] = sum(p["edited_by_split"] is False for p in subset)
        for arm in ARMS:
            group = [r for r in records if r["game"] == g and r["arm"] == arm
                     and r["pair"] in {p["pair"] for p in subset}]
            for k in ("steps", "recommendation", "complete", "agree", "override", "clipped",
                      "manual", "manual_turn", "manual_clipped", "manual_delivered", "manual_truncated",
                      "manual_policy_mentions", "manual_guide_mentions", "both_slots", "later_turn",
                      "manual_memory", "scratch",
                      "edited", "changed", "retested", "using_revised", "agree_revised", "errors", "fallback", "repair",
                      "calls", "requests", "usd", "blocked"):
                values[f"{arm}_{k}"] = sum(r[k] for r in group)
        out.append(dict(game=g, pairs=len(subset), starts=len({r["item"] for r in subset}), **values))
    return out


def behavior(cases, pairs, root=RUN):
    """Use the same P67 feature definitions on all four arms of scored pairs."""
    refs = references(cases)
    index = {c.pair: c for c in cases}
    for p in pairs:
        c = index[p["pair"]]
        for arm in ("text", "direct", *ARMS):
            if arm in ARMS:
                row = read(root / "finished" / (c.key(arm) + ".json"))
                rec = dict(score=row["score"], end=row["end"], moves=[t["action"] for t in row["turns"]],
                           info=[t["effects"] for t in row["turns"]])
            else:
                rec = refs[c.pair, "p66" if arm == "direct" else arm]
            assert rec["score"] == p[arm]
            yield dict(index=c.index, game=c.game, item=c.task.item_id, seat=c.task.evaluated_seat,
                       other=c.task.other_roles, arm=arm, **feature(c.game, rec))


def main():
    cases = panel()
    usage, pairs, records, decisions = compare(cases)
    totals = summaries(pairs, records)
    for label, rows in (("pairs", pairs), ("games", records), ("decisions", decisions),
                        ("summary", totals), ("behavior", list(behavior(cases, pairs)))):
        if rows:
            save_table(HERE / f"{label}.csv", rows)
    save_snapshot(HERE / "usage.json", usage)
    print(usage)
    for r in totals:
        print(r["game"], r["pairs"], "pairs", *(round(r[k], 3) for k in ("text","direct","read","edit")),
              "edits", r["edit_edited"], "uses", r["edit_using_revised"])


if __name__ == "__main__":
    main()
