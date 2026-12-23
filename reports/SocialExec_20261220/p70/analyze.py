"""Offline P70 accounting, mechanism audit and strictly paired comparisons."""
from __future__ import annotations

from collections import Counter
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p67.meter import charge
from reports.SocialExec_20261220.p69.analyze import ledger
from socialrsi.workspace.paths import digest
from socialrsi.workspace.unified import receipt

from .design import (HERE, MAX_TOKENS, ROOT, RUN, canonical, finished, key, old, panel, read,
                     references, save_snapshot, sha256_file)
from .play import advice, cache_path
from .run import branch

GAMES = ("ct", "rhs", "hanabi")
COMPARATORS = ("text", "direct", "read", "edit", "memory", "shadow")


def wtl(diffs):
    return "/".join(map(str, (sum(d > 0 for d in diffs), diffs.count(0), sum(d < 0 for d in diffs))))


def old_clip(event):
    """Replay the pre-P70 rendering on this exact output. Never execute the command."""
    if "preview_notice" not in event:
        return None
    clone = dict(event)
    clone.pop("preview_chars", None)
    receipt(clone, clone["preview_notice"], compact=False)
    return clone["preview_clipped"]


def verify_calls(c, row, start, receipts, root):
    a, reqs, turns = row["arm"], row["calls"], row["turns"]
    assert (row["key"], row["pair"], row["workspace"], row["opening"]) == (
        key(c, a), c.pair, c.template.sha256, c.task.opening_sha256)
    assert reqs[0]["stamp"] == start["prompt"] and turns[0]["view"] == start["view"]
    assert canonical(turns[0]["advice"]) == start["advice"]
    assert sum(t["calls"] for t in turns) == len(reqs)
    charged = Counter(r["turn_idx"] for r in receipts if r["ok"])
    expected = Counter(r["turn"] for r in reqs if not r["shared"])
    assert not expected - charged
    for i, call in enumerate(reqs, 1):
        point, shared = cache_path(root, c, a, row["fork"], call["turn"], i)
        memo = read(point)
        assert shared == call["shared"] and (not shared or call["cached"])
        assert memo["turn"] == call["turn"] and memo["stamp"] == call["stamp"]
        assert call["max_tokens"] == MAX_TOKENS
    assert all(t["calls"] == t["budget"]["model_calls"] <= 5 for t in turns)
    return len(reqs) - sum(r["shared"] for r in reqs)


def verify_fork(left, right):
    fork = branch(left)
    assert fork == right["fork"] and left["pair"] == right["pair"]
    assert not any(t["revision"]["shown"] for t in right["turns"])
    prefix = lambda row: [r["stamp"] for r in row["calls"] if r["turn"] < fork]
    assert prefix(left) == prefix(right)
    assert left["calls"][len(prefix(left))]["stamp"] != right["calls"][len(prefix(right))]["stamp"]
    for i in range(fork):
        t, s = left["turns"][i], right["turns"][i]
        assert t["advice"] == s["advice"] and t["view"] == s["view"]
        if i < fork - 1:
            assert t["action"] == s["action"] and t["revision"] == s["revision"]
        else:
            assert t["revision"]["alternative"] == s["revision"]["alternative"]
            assert t["revision"]["active_sha256"] == s["revision"]["active_sha256"]
    return next((x["turn"] for x, y in zip(left["turns"], right["turns"])
                 if x["action"] != y["action"]), None)


def audit(c, row, direct):
    """Reconstruct provenance from the logged scheduled receipts and prior review versions."""
    active, details, prefix = None, [], True
    for idx, t in enumerate(row["turns"]):
        assert t["turn"] == idx + 1
        r, b = t["revision"], t["budget"]
        auto = [e for e in t["bash"] if e.get("scheduled_check")]
        manual = [e for e in t["bash"] if not e.get("scheduled_check")]
        assert len(auto) == int(t["auto"]) and len(manual) == t["manual"]
        assert advice(auto[0] if auto else None) == t["advice"]
        assert len(t["bash"]) + r["guest_calls"] <= b["tool_calls"] <= 3 - int(r["reviewed"])
        assert r["reviewed"] <= b["subcalls"]
        if "candidate" in r:
            assert digest(r["candidate"].encode()) == r["candidate_sha256"]
        if r["reviewed"]:
            assert active is None and all(example < idx + 1 for example in r["examples"])
        if "active_sha256" in r:
            assert active == r["active_sha256"] and not r["reviewed"]
        if r["status"] == "accepted":
            assert r["historical_changes"] >= 1 and "active_sha256" not in r
            if c.game == "rhs":
                assert r["fixed_reply_delta"] > 0
            active = r["candidate_sha256"]
        elif r["status"] == "disabled":
            active = None
        alt = r.get("alternative")
        assert bool(r["shown"]) == (row["arm"] == "adaptive" and bool(alt))
        if alt:
            assert alt != t["advice"] and r["status"] == "active"
        if r["shown"]:
            assert auto[0]["result_delivered"] and auto[0]["receipt_chars"] <= 1400
        if prefix:
            assert direct["moves"][idx] == t["advice"]
        prefix = prefix and t["action"] == direct["moves"][idx]
        details.append(dict(
            key=row["key"], arm=row["arm"], game=c.game, item=c.task.item_id, seat=c.task.evaluated_seat,
            turn=t["turn"], calls=t["calls"], tool_calls=b["tool_calls"], auto=int(t["auto"]),
            delivered=int(bool(auto and auto[0]["result_delivered"])), clipped=int(t["clipped"]),
            manual=len(manual), manual_clipped=sum(bool(e.get("preview_clipped")) for e in manual),
            manual_delivered=sum(bool(e.get("result_delivered")) for e in manual),
            old_clipped=sum(bool(old_clip(e)) for e in manual),
            recovered=sum(bool(old_clip(e)) and not e.get("preview_clipped") for e in manual),
            errors=t["errors"], repair=int(t["repair"]), fallback=int(t["fallback"]),
            overrides=int(t["agree"] is False), review=int(r["reviewed"]), status=r["status"],
            written=int("candidate" in r), accepted=int(r["status"] == "accepted"),
            active=int("active_sha256" in r), guest_calls=r["guest_calls"], distinct=int(bool(alt)),
            shown=int(r["shown"]), matched=int(bool(alt and alt == t["action"])),
            adopted=int(bool(r["shown"] and alt == t["action"])), disabled=int(r["status"] == "disabled"),
            misfire=t["effects"].get("misfire", 0), critical=t["effects"].get("critical", 0),
            payoff=t["effects"].get("payoff"), same_prefix=int(prefix),
            rule=r.get("candidate_sha256") or r.get("active_sha256"), tested=r.get("tested"),
            historical_changes=r.get("historical_changes"), fixed_reply_delta=r.get("fixed_reply_delta"),
        ))
    if prefix:
        assert len(details) == len(direct["moves"]) and row["score"] == direct["score"]
    return details


COUNTS = ("calls", "tool_calls", "auto", "delivered", "clipped", "manual", "manual_clipped",
          "manual_delivered", "old_clipped", "recovered", "errors", "repair", "fallback",
          "overrides", "review", "written", "accepted", "active", "guest_calls", "distinct",
          "shown", "matched", "adopted", "disabled", "misfire", "critical")


def counts(rows):
    return {name: sum(r[name] for r in rows) for name in COUNTS}


def pair(c, left, right, refs, prior, baselines):
    parent = prior[c.pair]
    assert parent["item"] == c.task.item_id and parent["game"] == c.game
    assert parent["seat"] == c.task.evaluated_seat
    assert float(parent["text"]) == refs[c.pair, "text"]["score"]
    assert float(parent["direct"]) == refs[c.pair, "p66"]["score"]
    scores = {k: float(parent[k]) for k in ("text", "direct", "read", "edit")}
    baseline = {r["method"]: float(r["score"]) for r in baselines if all(
        r[k] == parent[k] for k in ("game", "item", "seat", "other"))}
    assert len(baseline) == 5
    fork = branch(left)
    assert bool(right) == bool(fork)
    split = verify_fork(left, right) if right else None
    scores.update(memory=baseline["CodeActMemory"], shadow=(right or left)["score"])
    differences = {"vs_" + k: left["score"] - score for k, score in scores.items()}
    return dict(index=c.index, game=c.game, item=parent["item"], seat=parent["seat"],
                other=parent["other"], pair=c.pair, **scores, adaptive=left["score"], **differences,
                fork=fork, first_action_split=split, **{"p68_" + k: v for k, v in baseline.items()})


def summarize(pairs, decisions, game):
    sample = [p for p in pairs if p["game"] == game]
    items = {p["item"] for p in sample}
    rows = [r for r in decisions if r["game"] == game and r["arm"] == "adaptive"]
    result = dict(game=game, pairs=len(sample), items=len(items), adaptive=mean(p["adaptive"] for p in sample),
                  forks=sum(bool(p["fork"]) for p in sample), steps=len(rows), **counts(rows))
    for name in COMPARATORS:
        deltas = [p["vs_" + name] for p in sample]
        result[name] = mean(p[name] for p in sample)
        result["vs_" + name] = mean(deltas)
        result["wtl_" + name] = wtl(deltas)
        if len(items) > 1:
            loo = [mean(p["vs_" + name] for p in sample if p["item"] != item) for item in items]
            result["omit_min_" + name] = min(loo)
            result["omit_max_" + name] = max(loo)
    return result


def compare(cases, root=RUN):
    seal = read(root / "frozen_manifest.json")
    assert seal == read(HERE / "preflight.json")
    assert all(sha256_file(ROOT / k) == v for k, v in seal["protocol"]["inputs"].items())
    usage, receipts = ledger(root)
    refs = references(cases)
    prior = {p["pair"]: p for p in table(old.HERE / "pairs.csv")}
    baselines = table(HERE.parent / "p68/pilot_episodes.csv")
    pairs, decisions, games = [], [], []
    for c in cases:
        left = read(finished(c, "adaptive", root))
        right = read(finished(c, "shadow", root)) if branch(left) else None
        assert bool(right) == finished(c, "shadow", root).exists()
        for row in (left, right):
            if row is None:
                continue
            logs = receipts[row["key"]]
            independent = verify_calls(c, row, seal["starts"][key(c, "adaptive")], logs, root)
            details = audit(c, row, refs[c.pair, "p66"])
            decisions.extend(details)
            games.append(dict(key=row["key"], pair=c.pair, game=c.game, arm=row["arm"], score=row["score"],
                              end=row["end"], steps=len(details), new_calls=independent,
                              shared_calls=len(row["calls"]) - independent, requests=len(logs),
                              usd=float(sum(charge(r) for r in logs)), **counts(details)))
        pairs.append(pair(c, left, right, refs, prior, baselines))
    usage.update(episodes=len(games), pairs=len(pairs), forks=len(games)-len(pairs),
                 shared_calls=sum(r["shared_calls"] for r in games),
                 new_calls=sum(r["new_calls"] for r in games))
    assert usage["successful"] >= usage["new_calls"] and usage["requests"] == sum(r["requests"] for r in games)
    summary = [summarize(pairs, decisions, g) for g in GAMES]
    comparisons = []
    for g in GAMES:
        selected = [r for r in pairs if r["game"] == g]
        for k in sorted(k for k in selected[0] if k.startswith("p68_")):
            diffs = [p["adaptive"] - p[k] for p in selected]
            comparisons.append(dict(game=g, method=k[4:], n=len(diffs), score=mean(p[k] for p in selected),
                                    adaptive=mean(p["adaptive"] for p in selected), delta=mean(diffs), wtl=wtl(diffs)))
    return usage, pairs, games, decisions, summary, comparisons


def main():
    usage, pairs, games, decisions, summary, comparisons = compare(panel())
    for name, rows in (("pairs", pairs), ("games", games), ("decisions", decisions), ("summary", summary),
                       ("baselines", comparisons)):
        save_table(HERE / (name + ".csv"), rows)
    save_snapshot(HERE / "usage.json", usage)
    print(usage)
    for row in summary:
        print(row["game"], {k: row[k] for k in ("text", "direct", "edit", "memory", "adaptive", "shadow",
                                               "review", "accepted", "shown", "adopted")})


if __name__ == "__main__":
    main()
