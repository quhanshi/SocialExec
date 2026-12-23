"""Audit the checked-seat experiment and export reproducible, seat-safe action traces."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p67.meter import charge
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design
from reports.SocialExec_20261220.p70.analyze import wtl
from reports.SocialExec_20261220.p70.archive import compact
from reports.SocialExec_20261220.p70.prefix import series
from reports.SocialExec_20261220.p70.verify import verify
from socialrsi.workspace.paths import digest
from .online import HERE, ROOT, key, prior_cost

COUNTS = ("calls", "manual", "errors", "manual_clipped", "field_help", "auto", "delivered", "override",
          "review", "candidate", "accepted", "rejected", "active", "suppressed", "shown", "matched",
          "fallback", "repair", "misfire", "critical")
COMPARATORS = ("text", "direct", "memory", "edit", "adaptive")


def audit_calls(root, case, row, start, receipts):
    calls = row["calls"]
    assert row["pair"] == case.pair and row["workspace"] == case.template.sha256
    assert row["opening"] == case.task.opening_sha256 and calls[0]["stamp"] == start["prompt"]
    assert row["turns"][0]["view"] == start["view"]
    assert design.canonical(row["turns"][0]["advice"]) == start["advice"]
    observed = Counter(r["turn_idx"] for r in receipts if r["ok"])
    assert not Counter(call["turn"] for call in calls) - observed
    for i, call in enumerate(calls, 1):
        saved = design.read(root / "memo" / row["key"] / f"{i:04d}.json")
        assert (saved["stamp"], saved["turn"]) == (call["stamp"], call["turn"])
        assert call["max_tokens"] == design.MAX_TOKENS
    assert len(calls) == sum(t["calls"] for t in row["turns"])


def analyze_turns(row, out):
    active = None
    for t in row["turns"]:
        r = t["revision"]
        b = t["budget"]
        assert b["model_calls"] == t["calls"] <= 5
        assert len(t["bash"])+r["guest_calls"] <= b["tool_calls"] <= 3-int(r["reviewed"])
        auto, = [e for e in t["bash"] if e.get("scheduled_check")]
        other = [e for e in t["bash"] if not e.get("scheduled_check")]
        assert len(other) == t["manual"] and not t["clipped"]
        if "candidate" in r:
            data = r["candidate"].encode("utf-8")
            assert digest(data) == r["candidate_sha256"]
            if out:
                file = out / "online_rules" / f"{row['key']}_t{t['turn']:02d}.txt"
                file.parent.mkdir(parents=True, exist_ok=True)
                if not file.exists():
                    file.write_bytes(data)
                assert file.read_bytes() == data
        if r["reviewed"]:
            assert active is None and max(r["examples"]) < t["turn"]
        if "active_sha256" in r:
            assert active == r["active_sha256"] and not r["reviewed"]
        if r["status"] == "accepted":
            assert r["historical_changes"] > 0 and "active_sha256" not in r
            active = r["candidate_sha256"]
        if r["status"] == "disabled":
            active = None
        alt = r.get("alternative")
        assert not r["shown"] or (alt and alt != t["advice"] and auto["result_delivered"])
        if r["status"] in ("suppressed", "disabled", "rejected_on_replay"):
            assert not r["shown"]
        matched = bool(r["shown"] and t["action"] == alt)
        payoff = t["effects"].get("payoff")
        yield dict(key=row["key"], game=row["game"], turn=t["turn"], calls=t["calls"],
                   auto=int(t["auto"]), delivered=int(auto["result_delivered"]), manual=t["manual"],
                   errors=t["errors"], manual_clipped=sum(bool(e.get("preview_clipped")) for e in other),
                   field_help=sum(bool(e.get("field_help")) for e in other), override=int(t["agree"] is False),
                   status=r["status"], review=int(r["reviewed"]), candidate=int("candidate" in r),
                   accepted=int(r["status"] == "accepted"), rejected=int(r["status"] == "rejected_on_replay"),
                   active=int("active_sha256" in r), suppressed=int(r["status"] == "suppressed"),
                   shown=int(r["shown"]), matched=int(matched), fallback=int(t["fallback"]),
                   repair=int(t["repair"]), misfire=t["effects"].get("misfire", 0),
                   critical=t["effects"].get("critical", 0), payoff=payoff,
                   alternative_vs_base_round=(2 * payoff * (1 if matched else -1)
                                              if r["shown"] and payoff is not None else None),
                   rule=r.get("candidate_sha256") or r.get("active_sha256"),
                   tested=r.get("tested"), historical_changes=r.get("historical_changes"),
                   eligible=r.get("eligible_changes"), fixed_reply_delta=r.get("fixed_reply_delta"),
                   abstention=r.get("abstention"))


def counts(rows):
    return {k: sum(t[k] for t in rows) for k in COUNTS}


def condition(case, old, row, calls, details):
    assert old["pair"] == row["pair"] and old["seat"] == case.task.evaluated_seat
    scores = {k: float(old[k]) for k in COMPARATORS}
    return dict(key=row["key"], pair=case.pair, game=case.game, item=old["item"], seat=old["seat"],
                other=old["other"], score=row["score"], end=row["end"], **scores,
                **{"vs_" + k: row["score"]-v for k, v in scores.items()},
                steps=len(details), requests=len(calls), usd=float(sum(charge(r) for r in calls)), **counts(details))


def summarize(games):
    rows = []
    for group in ("ct", "rhs", "hanabi"):
        xs = [r for r in games if r["game"] == group]
        if not xs:
            continue
        items = {p["item"] for p in xs}
        row = dict(game=group, n=len(xs), items=len(items), score=mean(r["score"] for r in xs),
                   steps=sum(r["steps"] for r in xs), usd=sum(r["usd"] for r in xs), **counts(xs))
        for name in COMPARATORS:
            deltas = [p["vs_" + name] for p in xs]
            row[name] = mean(r[name] for r in xs)
            row["vs_" + name] = mean(deltas)
            row["wtl_" + name] = wtl(deltas)
        if len(items) > 1:
            omitted = [mean(r["vs_text"] for r in xs if r["item"] != item) for item in items]
            row.update(omit_min=min(omitted), omit_max=max(omitted))
        rows.append(row)
    return rows


def compare(partial=False):
    seal = design.read(ROOT / "frozen_manifest.json")
    expected = design.read(HERE / "preflight_joint.json")
    assert seal["protocol"] == expected["protocol"] and seal["starts"] == expected["starts"]
    assert all(design.sha256_file(design.ROOT / p) == h for p, h in seal["protocol"]["inputs"].items())
    prior = prior_cost()
    assert prior == Decimal(seal["prior"])
    usage, receipts = ledger(ROOT)
    total = prior + Decimal(usage["booked"])
    assert total <= design.CAP
    usage.update(prior=str(prior), combined=str(total))
    baseline = {r["pair"]: r for r in table(design.HERE / "pairs.csv")}
    games, details, traces = [], [], {}
    for case in design.panel():
        name = key(case)
        if name not in seal["keys"]:
            continue
        path = ROOT / "finished" / (name + ".json")
        if partial and not path.exists():
            continue
        row = design.read(path)
        assert row["key"] == name
        audit_calls(ROOT, case, row, seal["starts"][name], receipts[name])
        steps = list(analyze_turns(row, None if partial else HERE))
        games.append(condition(case, baseline[case.pair], row, receipts[name], steps))
        details.extend(steps)
        traces[name] = compact(row)
    if not partial:
        progress = design.read(ROOT / "progress.json")
        assert progress["state"] == "completed" and set(traces) == set(seal["keys"])
        assert usage["unsettled"] == usage["unpriced"] == 0 and total == Decimal(progress["combined"])
        assert sum(g["requests"] for g in games) == usage["requests"]
        design.save_snapshot(HERE / "online_usage.json", usage)
        design.frozen(HERE / "online_trajectories.json", {"seal": design.canonical(expected), "rows": traces})
        for name, rows in (("games", games), ("decisions", details), ("summary", summarize(games))):
            save_table(HERE / f"online_{name}.csv", rows)
    return usage, summarize(games)


def native(replay_prefix):
    trace = design.read(HERE / "online_trajectories.json")
    assert trace["seal"] == design.canonical(design.read(HERE / "preflight_joint.json"))
    rows = trace["rows"]
    cases = design.panel()
    refs = design.references(cases)
    checks, gaps, changes = [], [], []
    with ThreadPoolExecutor(max_workers=1) as pool:
        futures = [pool.submit(verify, c, rows[key(c)], refs[c.pair, "p66"]) for c in cases if key(c) in rows]
        for f in futures:
            check, diffs = f.result()
            checks.append(check)
            gaps.extend(diffs)
        assert len(checks) == len(rows)
        save_table(HERE / "online_checks.csv", checks)
        if gaps:
            save_table(HERE / "online_deviations.csv", gaps)
        print("Verified", len(checks), "episodes and", len(gaps), "deviations", flush=True)
        if replay_prefix:
            jobs = [pool.submit(series, c, refs[c.pair, "p66"], rows[key(c)], ROOT)
                    for c in cases if key(c) in rows]
            changes = [x for job in jobs for x in job.result()]
            assert len(changes) == len(gaps)
            if changes:
                save_table(HERE / "online_prefix.csv", changes)
            print("Prefix replay complete")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("audit", "partial", "verify", "prefix"), default="audit", nargs="?")
    args = parser.parse_args()
    if args.mode in ("verify", "prefix"):
        native(args.mode == "prefix")
        return
    usage, summary = compare(partial=args.mode == "partial")
    print(usage)
    for r in summary:
        print({k:r[k] for k in ("game", "n", "score", "text", "adaptive", "errors", "review",
                                 "accepted", "active", "shown", "matched")})


if __name__ == "__main__":
    main()
