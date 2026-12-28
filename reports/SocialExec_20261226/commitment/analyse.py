"""Read-only aggregation for the local paired development ledgers. Never exports prompts or free text."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from socialrsi.experiments.hanabi_gap import design, hle, scoring
from socialrsi.experiments.socialexec_loop import gateway, ledger, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.commitment import comparison, followup, study
from socialrsi.experiments.socialexec_study.common import mean
from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.workspace.hanabi_faces import compact_hint

OUT = Path(__file__).parent
CONTROL, TREATMENT = study.ARMS
EXTRA = comparison.NAME


def write_table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def receipt(rows):
    return dict(calls=len(rows), input_tokens=sum(r["ni"] for r in rows),
                output_tokens=sum(r["no"] for r in rows), cached_input=sum(r["hit"] or 0 for r in rows),
                usd=str(sum((Decimal(r["usd"]) for r in rows), Decimal(0))),
                finish=dict(Counter(r["finish"] for r in rows)))


def audit_wire(db):
    totals = Counter()
    for scenario, trial, body, sig in db.execute("SELECT scenario,trial,body,sig FROM req"):
        owner, key, *_ = scenario.split("/")
        messages = json.loads(body)["messages"]
        require(sha(body) == sig and gateway.wire(messages, trial) == body, "wire mismatch")
        u = json.loads(messages[1]["content"])
        prompt.public_only(u)
        require(key not in body and not set(u) & {"case", "block", "branch", "at_risk", "scored", "partner_move"},
                "scoring context in request")
        if "commitment" in u:
            require(owner in (TREATMENT, EXTRA), "treatment sent to control")
            totals["commitment"] += 1
        if "comparison" in u:
            require(owner == EXTRA and u["comparison"] == comparison.effects(u), "invalid public comparison")
            totals["comparison"] += 1
        totals["verified"] += 1
    return dict(totals)


def read_stage(stage, *, follow=False, original=False):
    target = stage+"_comparison" if follow else stage
    if original:
        if __package__:
            from . import reference
        else:
            import reference
        items, spec, _ = reference.setup()
        target = "native_reference"
    elif follow:
        with closing(ledger.open_db(study.ROOT/"gap", True)) as source:
            items = followup.panel(stage, source)
            spec = followup.manifest(stage, items, source)
    else:
        items = study.panel(stage)
        spec = study.manifest(stage, items)
    with closing(ledger.open_db(study.ROOT/target, True)) as db:
        db.execute("BEGIN")
        pin = db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0]
        require(pin == dump(spec), "unexpected protocol")
        data = {k: json.loads(v) for k, v in db.execute("SELECT scenario,payload FROM done")}
        require(data and set(data) == {k for k, _ in items[:len(data)]}, "incomplete panel prefix")
        status = ledger.status(db)
        require(not status["states"].get("held"), "live requests")
        groups, owners = defaultdict(list), defaultdict(list)
        done, billed = [], []
        for r in db.execute("SELECT scenario,turn,ni,no,hit,model,finish,usd FROM req WHERE state='ok' ORDER BY id"):
            owner, key, *_ = r["scenario"].split("/")
            require(owner in (*study.ARMS, EXTRA, "registration", "H"), "unexpected owner")
            bucket = ("judgment" if not r["turn"] else "plan") if owner == "registration" else owner
            billed.append(r)
            if key in data:
                done.append(r)
                groups[bucket].append(r)
                owners[key, owner].append(r)
        money = {k: status[k] for k in ("states", "usd", "estimated", "drop", "protected", "peak_guard", "duration")}
        money.update(all_calls=receipt(billed), complete=receipt(done), wire=audit_wire(db),
                     breakdown={k: receipt(v) for k, v in groups.items()},
                     models=dict(Counter(r["model"] for r in billed)), design_sha256=sha(pin))
        require(Decimal(money["all_calls"]["usd"]) == Decimal(money["usd"]), "receipt mismatch")
    return [(k, v, data[k]) for k, v in items[:len(data)]], owners, money


def wallet_delta(native):
    with closing(ledger.open_db(study.ROOT/"gap", True)) as start, closing(
            ledger.open_db(study.ROOT/native, True)) as end:
        require(start.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] ==
                end.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0], "different billing accounts")
        first = start.execute("SELECT val FROM wallet ORDER BY rowid LIMIT 1").fetchone()[0]
        last = end.execute("SELECT val FROM wallet ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        return str(Decimal(first) - Decimal(last))


def counts(events):
    return dict(automatic=sum(e["automatic"] for e in events),
                checked=sum(bool(e.get("checked")) for e in events),
                schedules=sum(bool(e.get("scheduled")) for e in events),
                interrupted=sum(e.get("requested_auto") is True and bool(e.get("scheduled")) for e in events),
                new_watch=sum(bool(e.get("update")) for e in events),
                cancel=sum("update" in e and e["update"] is None for e in events),
                unused_p=sum("unused_p" in e for e in events))


def gap_rows(items, owners):
    rows, table = [], []
    with hle.HLE(study.CACHE) as engine:
        for key, c, pair in items:
            target = design.anchors(design.start(engine, c))
            require(len(owners[key, "registration"]) == 2, "wrong registration count")
            for field in ("judgment", "plan"):
                require(pair[CONTROL]["raw"][field] == pair[TREATMENT]["raw"][field], "registration changed")
            for arm, item in pair.items():
                raw, events = item["raw"], item["audit"]
                r = scoring.score(engine, c, raw)
                require(r == item["scored"] and r["method"] == arm, "scoring mismatch")
                rows.append(r)
                j = raw["judgment"]
                row = {k: v for k, v in r.items() if k not in ("paths", "mode", "origin")}
                row.update(side_correct=j.get("side") == c.initial if r["judgment"] is not None else None,
                           target_correct=j.get("target_slot") == target[c.initial] if r["judgment"] is not None else None,
                           critical_correct=sorted(j["critical"]) == sorted(target.values()) if r["judgment"] is not None else None,
                           target_in_critical=j["target_slot"] in j["critical"] if r["judgment"] is not None else None,
                           prefix_auto=sum(e["automatic"] for e in events["prefix"]),
                           prefix_actions=" ".join(map(compact_hint, raw["middle"])))
                decisions = events["prefix"].copy()
                for name in ("valid", "changed"):
                    p = next((x for x in r["paths"] if x["path"] == name), {})
                    event = events.get(p.get("side")) or {}
                    if event:
                        decisions.append(event)
                    for field in ("early", "opportunity", "action", "saved", "loss", "hit", "exact", "stale", "error"):
                        row[name+"_"+field] = compact_hint(p.get(field)) if field == "action" else p.get(field)
                    for field in ("automatic", "program", "checked"):
                        row[name+"_"+field] = event.get(field)
                cost = receipt(owners[key, arm])
                row.update(counts(decisions), comparisons=item.get("comparisons"), calls=cost["calls"], usd=cost["usd"])
                table.append(row)
    return rows, table


def contrast(samples):
    if not samples:
        return {"conditions": 0, "openings": 0, "mean": None, "bootstrap95": None}
    result = clustered(samples)
    result["condition_wdl"] = [sum(d > 0 for _, d in samples), sum(d == 0 for _, d in samples),
                               sum(d < 0 for _, d in samples)]
    return result


def gap_section(rows, table, budget, left=TREATMENT, right=CONTROL):
    subset = [r for r in rows if r["budget"] == budget]
    arms = (right, left)
    keys = {r["case"] for r in subset if r["method"] == left}
    bank = {a: {r["case"]: r for r in subset if r["method"] == a and r["case"] in keys} for a in arms}
    require(bank[left].keys() == bank[right].keys(), "unmatched rescue")
    common = [k for k in bank[right] if all(bank[a][k]["both"] is not None for a in arms)]
    strict = [k for k in common if all(bank[a][k]["judgment"] is True and len(bank[a][k]["paths"]) == 2
              and all(p["opportunity"] for p in bank[a][k]["paths"]) for a in arms)]
    def diff(keys):
        return contrast([(bank[right][k]["block"], 100*(bank[left][k]["both"]-bank[right][k]["both"]))
                         for k in keys])
    def path_diff(path, metric):
        def value(a, k):
            return next(p[metric] for p in bank[a][k]["paths"] if p["path"] == path)
        return contrast([(bank[right][k]["block"], 100*(value(left, k)-value(right, k))) for k in strict])
    def arm_summary(arm):
        tab = [x for x in table if x["case"] in keys and x["method"] == arm]
        detail = [x for x in tab if x["case"] in strict]
        return dict(all=scoring.summary(list(bank[arm].values())),
                    common_both=scoring.fraction(bank[arm][k]["both"] for k in common),
                    strict=scoring.summary([bank[arm][k] for k in strict]),
                    execution={name: sum(x[name] is True for x in detail) for name in
                               ("valid_automatic", "changed_automatic", "valid_program", "changed_program",
                                "valid_checked", "changed_checked")},
                    watch_totals={name: sum(x[name] for x in tab) for name in counts([])},
                    by_wait={str(w): scoring.fraction(r["both"] for r in bank[arm].values() if r["wait_limit"] == w)
                             for w in (1, 3)})
    return dict(common_delta_pp=diff(common), strict_delta_pp=diff(strict), strict_keys=strict,
                strict_hit_pp=path_diff("valid", "hit"), strict_rescue_pp=path_diff("changed", "saved"),
                strict_stale_pp=path_diff("changed", "stale"),
                arms={a: arm_summary(a) for a in arms})


def native_rows(items, owners):
    table = []
    for key, job, pair in items:
        spec = job.spec
        for arm in pair:
            item = pair[arm]
            turns, events = item.get("turns", []), item.get("audit", [])
            attempts = [v for t in turns for v in t["attempts"]]
            forecasts = [(t["settled"]["active"], t["settled"]["y"]) for t in turns
                         if t["settled"]["active"] is not None and t["settled"]["y"] is not None]
            added_plays = [t for t in turns if t["move"]["action_type"] == "PLAY"
                           and t["base"]["move"]["action_type"] != "PLAY"]
            checks = [t for t, e in zip(turns, events) if e.get("checked")]
            cost = receipt(owners[key, arm])
            ok = item["score"] is not None
            if ok:
                require(item["opening"] == spec["opening"] and item["pair"] == spec["pair_key"]
                        and item["seat"] == spec["seat"], "native pairing mismatch")
                require(all(t["public_feedback"][0]["move"] == t["move"] for t in turns), "feedback mismatch")
                if arm == "H":
                    require(cost["calls"] == len(attempts), "H receipt mismatch")
                elif arm != "Program":
                    require(len(turns) == len(events) and cost["calls"] == len(attempts), "audit mismatch")
                    require(all(e["automatic"] == (t["review"] is None) for e, t in zip(events, turns)),
                            "review mismatch")
                else:
                    require(all(t["move"] == t["base"]["move"] and t["program"] and not t["changed"]
                                for t in turns) and not cost["calls"], "frozen baseline mismatch")
            row = dict(case=key, deck=spec["base_unit"], seat=spec["seat"], partner=spec["partner"],
                       arm=arm, score=item["score"], termination=item.get("termination", item.get("failure")),
                       life_exhausted=item.get("auxiliary", {}).get("life_exhausted"),
                       critical_discards=item.get("auxiliary", {}).get("critical_discards"),
                       own_misfires=sum(bool(t["public_feedback"][0]["misfire"]) for t in turns) if ok else None,
                       added_plays=len(added_plays) if ok else None,
                       added_misfires=sum(bool(t["public_feedback"][0]["misfire"]) for t in added_plays) if ok else None,
                       forecast_n=len(forecasts) if ok else None,
                       brier=mean((p-y)**2 for p, y in forecasts),
                       calls=cost["calls"], usd=cost["usd"], input_tokens=cost["input_tokens"],
                       output_tokens=cost["output_tokens"], turns=len(turns) if ok else None,
                       manual=sum(not t["program"] for t in turns) if ok else None,
                       overrides=sum(t["move"] != t["base"]["move"] for t in turns) if ok else None,
                       tests=sum("pytest" in v for v in attempts) if ok else None,
                       installs=sum(t["edit"] == "install" for t in turns) if ok else None,
                       replay=sum(bool(v.get("saw_replay")) for v in attempts) if ok else None,
                       checked_overrides=sum(t["move"] != t["base"]["move"] for t in checks)
                       if ok and arm in (TREATMENT, EXTRA) else None,
                       comparisons=item.get("comparisons"))
            row.update(counts(events) if arm not in ("Program", "H") else {k: None for k in counts([])})
            if arm == "H" and ok:
                row["automatic"] = sum(t["review"] is None for t in turns)
            table.append(row)
    return table


def native_section(table, variant=TREATMENT, control=CONTROL):
    arms = (control, variant, "Program")
    by_case = defaultdict(dict)
    for row in table:
        by_case[row["case"]][row["arm"]] = row
    common = [group for group in by_case.values() if all(group[a]["score"] is not None for a in arms)]
    def arm_summary(arm):
        rows = [g[arm] for g in common]
        missing = [k for k, g in by_case.items() if g[arm]["score"] is None]
        metrics = ["turns", "manual", "overrides", "tests", "installs", "replay", "life_exhausted",
                   "critical_discards", "own_misfires", "added_plays", "added_misfires", "forecast_n"]
        if arm == "H":
            metrics.append("automatic")
        elif arm != "Program":
            metrics.extend(counts([]))
        if arm in (TREATMENT, EXTRA):
            metrics.append("checked_overrides")
        if arm == EXTRA:
            metrics.append("comparisons")
        return dict(mean=mean(r["score"] for r in rows), missing=missing,
                    mean_game_brier=mean(r["brier"] for r in rows if r["brier"] is not None),
                    watching=sum(bool(r["new_watch"]) for r in rows), reviewed=sum(bool(r["checked"]) for r in rows),
                    totals={k: sum(r[k] for r in rows) for k in metrics},
                    by_partner={p: mean(r["score"] for r in rows if r["partner"] == p)
                                for p in sorted({r["partner"] for r in rows})})
    pairs = ((variant, control), (variant, "Program"), (control, "Program"))
    comparisons = {a+"-"+b: contrast([(g[a]["deck"], g[a]["score"] - g[b]["score"]) for g in common])
                   for a, b in pairs}
    if len(common) < len(by_case):
        # All scheduled decks have two seats. A missing native score can be anywhere in [0,25].
        for a, b in pairs:
            def score(g, arm, fallback):
                return g[arm]["score"] if g[arm]["score"] is not None else fallback
            comparisons[a+"-"+b]["all_condition_bounds"] = [
                mean(score(g, a, x)-score(g, b, 25-x) for g in by_case.values()) for x in (0, 25)]
    return dict(conditions=len(by_case), common=len(common), arms={a: arm_summary(a) for a in arms},
                contrasts=comparisons)


def gap_report():
    gap, owners, cost1 = read_stage("gap")
    extra, new_calls, cost2 = read_stage("gap", follow=True)
    by_case = {k: pair for k, _, pair in gap}
    effective = []
    for key, _, pair in extra:
        first = by_case[key][TREATMENT]
        second = pair[EXTRA]
        require(all(first["raw"][field] == second["raw"][field] for field in ("judgment", "plan", "middle"))
                and first["audit"]["prefix"] == second["audit"]["prefix"], "follow-up history changed")
        by_case[key][EXTRA] = second
        changed = {r["scenario"].split("/", 1)[1] for r in new_calls[key, EXTRA]}
        # Each new branch replaces all of its original attempts. Count reused inference costs only once.
        inherited = [r for r in owners[key, TREATMENT] if r["scenario"].split("/", 1)[1] not in changed]
        owners[key, EXTRA] = inherited + new_calls[key, EXTRA]
        effective.extend(owners[key, EXTRA])
    cost2["with_reused_actor_calls"] = receipt(effective)
    rows, table = gap_rows(gap, owners)
    sections = {}
    for budget in ("tight", "open"):
        if not any(r["budget"] == budget for r in rows):
            continue
        primary = gap_section(rows, table, budget)
        if any(r["budget"] == budget and r["method"] == EXTRA for r in rows):
            primary["followup"] = gap_section(rows, table, budget, EXTRA, CONTROL)
            paired = gap_section(rows, table, budget, EXTRA, TREATMENT)
            primary["versus_plan"] = {k: v for k, v in paired.items() if k != "arms"}
        sections[budget] = primary
    return table, sections, cost1, cost2


def main():
    table, sections, cost1, cost2 = gap_report()
    follow = (study.ROOT/"native_comparison"/"loop.sqlite3").is_file()
    native, owners, cost3 = read_stage("native", follow=follow)
    games = native_rows(native, owners)
    costs = [cost1, cost2, cost3]
    require(cost1["protected"]+cost2["protected"] <= 5 and cost3["protected"] <= 5, "over budget")
    report = dict(gap=sections, native=native_section(games, EXTRA if follow else TREATMENT),
                  costs=dict(gap=cost1, comparison=cost2, native=cost3,
                             wallet_delta_usd=wallet_delta("native_comparison" if follow else "native"),
                             total_usd=str(sum(Decimal(c["usd"]) for c in costs))))
    if (study.ROOT/"sibling"/"loop.sqlite3").is_file():
        if __package__:
            from . import sibling
        else:
            import sibling
        rows, report["sibling"], extra = sibling.report()
        write_table(OUT/"sibling.csv", rows)
        require(cost1["protected"]+cost2["protected"]+extra["protected"] <= 5, "over diagnostic budget")
        report["costs"]["sibling"] = extra
        costs.append(extra)
    if (study.ROOT/"native_reference"/"loop.sqlite3").is_file():
        refs, usage, original = read_stage("native", original=True)
        games.extend(native_rows(refs, usage))
        games.sort(key=lambda row: (row["case"], row["arm"]))
        report["original_control"] = native_section(games, EXTRA, "H")
        report["original_control"]["contrasts"]["Hf-H"] = native_section(games, CONTROL, "H")["contrasts"]["Hf-H"]
        require(cost3["protected"]+original["protected"] <= 5, "native limit")
        report["costs"].update(original=original, wallet_delta_usd=wallet_delta("native_reference"))
        costs.append(original)
        if (study.ROOT/"native_forks"/"loop.sqlite3").is_file():
            if __package__:
                from . import native_forks
            else:
                import native_forks
            rows, report["native_forks"], forks = native_forks.report()
            write_table(OUT/"native_forks.csv", rows)
            require(cost3["protected"]+original["protected"]+forks["protected"] <= 5, "native forks limit")
            report["costs"].update(forks=forks, wallet_delta_usd=wallet_delta("native_forks"))
            costs.append(forks)
    report["costs"]["total_usd"] = str(sum(Decimal(c["usd"]) for c in costs))
    report["costs"]["expected_debit_usd"] = str(sum(Decimal(c["estimated"]) for c in costs))
    require(Decimal(report["costs"]["wallet_delta_usd"]) <= 10, "wallet spending limit exceeded")
    write_table(OUT/"gap.csv", table)
    write_table(OUT/"native.csv", games)
    (OUT/"result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                                   encoding="utf-8")
    print(len({r["case"] for r in table}), "paired rescues,", len(native), "paired full games,",
          report["costs"]["total_usd"], "USD")


if __name__ == "__main__":
    main()
