"""Offline matched comparisons. Run from the repository root with -m reports.SocialExec_20261227.main.analyze.

Only --export writes CSVs. Scores stay on each task's native scale. Opening means and
bootstrap intervals give each distinct opening SHA equal weight, including all seats and
repetitions of that opening together. Condition means and W/T/L are also shown separately.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import json
import math
from pathlib import Path
import re
from statistics import fmean

from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_main import budget, native
from socialrsi.experiments.socialexec_study.statistics import clustered

if __package__:
    from . import extra_pairs
else:
    import extra_pairs

HERE = Path(__file__).resolve().parent
RUN = Path("runs/socialexec_main_20261227")
PANEL = {"C": "C58", "F": "F48", "R": "R48", "S": "S18"}
EXTERNAL = ("CodeAct", "CodeActMemory", "ToM-Guide", "Hypothetical Minds", "Sherlock", "KR", "Structured")
require = native.require


def historical(cases):
    """Join each archived observation to its original manifest before using the score."""
    sources = {**native.panel(), **extra_pairs.panel(), **extra_pairs.ct_panel(), **extra_pairs.rhs_panel()}
    require(len(cases) == len({r["pair_key"] for r in cases.values()}) == 208
            and cases.keys() == sources.keys(), "archive coverage changed")
    for k, row in cases.items():
        require(row["pair_key"] == native.pair(row) == sources[k]["pair_key"]
                and row["opening_sha256"] == sources[k]["opening_sha256"], f"archive pair mismatch {k}")

    base = {r["key"]: r for r in native.rows(HERE.parent / "paired_native/scores.csv")}
    result = {}
    for a in native.rows(HERE.parent / "paired_auto/scores.csv"):
        k = a["key"]
        b, case = base[k], cases[k]
        require(k not in result and a["pair"] == b["pair"] == case["pair_key"]
                and b["opening"] == case["opening_sha256"]
                and all(a[x] == b[x] for x in ("Text", "Program"))
                and a["EveryTurn"] == b["SocialExec"], f"prior 36 mismatch {k}")
        result[k] = {"old36_" + f: float(a[f]) for f in ("Text", "Program", "EveryTurn", "Delegated")}
        result[k].update({"P68_"+f: float(b[f]) for f in EXTERNAL if b[f]})
    require(len(result) == len(base) == 36, "prior 36 incomplete")

    # games.csv identifies the underlying episodes, native.csv only provides an aggregate.
    warning = []
    for a in native.rows(HERE.parent / "mechanism_test/games.csv"):
        if a["group"] == "warning":
            k = a["key"]
            b = base[k]
            require(a["game"] == b["game"] == "hanabi" and a["opening"] == b["unit"]
                    and a["seat"] == b["seat"] and a["opponent"] == b["partner"]
                    and "old36_Warning" not in result[k], f"warning mismatch {k}")
            result[k]["old36_Warning"] = float(a["score"])
            warning.append(float(a["score"]))
    aggregate, = [r for r in native.rows(HERE.parent / "mechanism_test/native.csv")
                  if r["comparison"] == "warning_hanabi" and r["group"] == "warning"]
    require(len(warning) == int(aggregate["n"]) == 24
            and math.isclose(fmean(warning), float(aggregate["score"])), "warning aggregate mismatch")
    for k, r in extra_pairs.reference().items():
        result[k] = {"old96_" + ("OfficialText" if a == "Text" else a): s for a, s in r.items()}
    for group, data in (("C58", extra_pairs.ct_reference()), ("S18", extra_pairs.rhs_reference())):
        for k, r in data.items():
            result[k] = {group+"_Text": r["Text"]}
    require(result.keys() == cases.keys(), "missing historical reference")
    return result, {k: r.get("text_source") or "official_text_96" for k, r in sources.items()}


def observe(root, key, case, arm):
    file = root / "episodes" / arm / (key+".json")
    if not file.is_file():
        status = "unfinished" if (root / "progress" / arm / file.name).exists() else "absent"
        return {arm: None, arm+"_status": status}
    data = json.loads(file.read_bytes())
    record = data["record"]
    require(record["pair"] == case["pair_key"] and record["opening"] == case["opening_sha256"],
            f"episode pair mismatch {arm}/{key}")
    score = record["score"]
    require(score is None or type(score) in (float, int) and math.isfinite(score), f"bad score {arm}/{key}")
    if score is not None:
        require(arm == "text" or record["initial"], f"missing program digest {arm}/{key}")
        require(arm == "program" or data["route"], f"missing provider {arm}/{key}")
    recovered = any(t.get("recovered_envelope") or any(a.get("recovered_envelope") for a in t.get("attempts", ()))
                    for t in record["turns"])
    return {arm: score, arm+"_route": "offline" if arm == "program" else data["route"], arm+"_initial": record["initial"],
            arm+"_recovered_envelope": recovered,
            arm+"_turns": len(record["turns"]), arm+"_end": record["termination"],
            arm+"_status": "scored" if score is not None else "unscored"}


def providers(root):
    """Use request origins, not the process that wrote the terminal score."""
    sites = defaultdict(set)
    for route in budget.ROUTES:
        if (root / route / "loop.sqlite3").is_file():
            with closing(ledger.open_db(root / route, True)) as db:
                for (key,) in db.execute("SELECT DISTINCT scenario FROM req WHERE state='ok'"):
                    sites[tuple(key.split("/")[:2])].add("second" if route in budget.FOLLOWUPS else route)
    cache = root / "sybil/cache"
    for path in cache.rglob("*.json"):
        sites[path.relative_to(cache).parts[:2]].add("sybil")
    return {k: "+".join(sorted(v)) for k, v in sites.items()}


def observations(arms, root=RUN):
    cases = json.loads((HERE/"conditions.json").read_bytes())
    refs, origins = historical(cases)
    for arm in arms:
        known = {p.stem for p in (root / "episodes" / arm).glob("*.json")}
        require(known <= cases.keys(), f"unexpected {arm} files {known - cases.keys()}")
    rows = []
    sources = providers(root)
    for key, case in cases.items():
        row = dict(key=key, panel=PANEL.get(key[0], "paired36"), **case,
                   old_text_source=origins[key], **refs[key])
        for arm in arms:
            row.update(observe(root, key, case, arm))
            if arm != "program" and row[arm] is not None:
                row[arm+"_completed_on"] = row[arm+"_route"]
                source = sources.get((arm, key))
                if not row[arm+"_turns"]:
                    require(not source, f"request without an opportunity {arm}/{key}")
                    source = "none"
                if source:
                    row[arm+"_route"] = source
        for arm in arms:
            if arm not in ("text", "program"):
                for ref in ("program", "text"):
                    paired = row[arm] is not None and row[ref] is not None
                    if ref == "program" and paired:
                        paired = row[arm+"_initial"] == row["program_initial"]
                    row[arm+"_minus_"+ref] = row[arm]-row[ref] if paired else None
        rows.append(row)
    return rows, sorted({a for r in refs.values() for a in r})


def mean(rows, field):
    """Give all matched conditions within an opening equal weight, then average openings."""
    values = defaultdict(list)
    for r in rows:
        values[r["opening_sha256"]].append(r[field])
    return fmean(fmean(v) for v in values.values()) if values else None


def coverage(rows, arm):
    scored = [r for r in rows if r.get(arm) is not None]
    return dict(arm=arm, conditions=len(rows), scored=len(scored),
                openings=len({r["opening_sha256"] for r in scored}),
                opening_mean=mean(scored, arm), condition_mean=fmean(r[arm] for r in scored) if scored else None)


def compare(rows, arm, ref, *, common=()):
    """Never substitute another text source for an unplayed condition."""
    matched, different = [], 0
    for row in rows:
        if any(row.get(k) is None for k in (arm, ref, *common)):
            continue
        if ref == "program" or "program" in common:
            if any(row[k+"_initial"] != row["program_initial"] for k in (arm, *common) if k != "text"):
                different += 1
                continue
        matched.append(row)
    diffs = [(r["opening_sha256"], r[arm]-r[ref]) for r in matched]
    result = clustered(diffs)
    low, high = result["bootstrap95"] or (None, None)
    leave_one = [v for v in result["leave_one_out"].values() if v is not None]
    return dict(arm=arm, ref=ref, sample="common" if common else "pairwise",
                conditions=len(rows), arm_scored=sum(r.get(arm) is not None for r in rows),
                ref_scored=sum(r.get(ref) is not None for r in rows), different_initial=different,
                paired=len(diffs), openings=result["openings"], arm_mean=mean(matched, arm),
                ref_mean=mean(matched, ref), delta=result["mean"], low95=low, high95=high,
                leave_one_min=min(leave_one, default=None), leave_one_max=max(leave_one, default=None),
                condition_arm=fmean(r[arm] for r in matched) if matched else None,
                condition_ref=fmean(r[ref] for r in matched) if matched else None,
                condition_delta=fmean(d for _, d in diffs) if diffs else None,
                win=sum(d > 0 for _, d in diffs), tie=sum(d == 0 for _, d in diffs),
                loss=sum(d < 0 for _, d in diffs),
                opening_win=result["win_draw_loss"][0], opening_tie=result["win_draw_loss"][1],
                opening_loss=result["win_draw_loss"][2])


def sensitivity(rows, arm, ref):
    """Remove whole openings together, including the other seat and any repeat."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["opening_sha256"]].append(r)
    subsets = {"strict_format": [], "paid_only": []}
    if ref == "text":
        subsets["same_provider"] = []
    for group in groups.values():
        if any(r.get(a) is None for r in group for a in (arm, ref)):
            continue
        if not any(r.get(a+"_recovered_envelope") for r in group for a in (arm, ref)):
            subsets["strict_format"].extend(group)
        sites = {part for r in group for a in (arm, ref) for part in r[a+"_route"].split("+")}
        sites -= {"none", "offline"}
        if "sybil" not in sites:
            subsets["paid_only"].extend(group)
        if ref == "text" and len(sites) <= 1:
            subsets["same_provider"].extend(group)
    return subsets


def endings(rows, arm, ref="text"):
    """Descriptive partition of the total paired difference, retaining original weights."""
    pairs = [r for r in rows if r.get(arm) is not None and r.get(ref) is not None]
    sizes = Counter(r["opening_sha256"] for r in pairs)
    groups = defaultdict(list)
    for r in pairs:
        groups[r[arm+"_end"],r[ref+"_end"]].append(r)
    for (a, b), group in sorted(groups.items()):
        weights = [1 / (len(sizes) * sizes[r["opening_sha256"]]) for r in group]
        yield dict(arm=arm, ref=ref, arm_end=a, ref_end=b, conditions=len(group),
                   weight=math.fsum(weights),
                   contribution=math.fsum(w*(r[arm]-r[ref]) for w,r in zip(weights,group)))


def tables(methods, root=RUN):
    arms = (*methods, "program", "text")
    require(len(set(arms)) == len(arms) and all(re.fullmatch(r"[a-zA-Z0-9_-]+", a) for a in methods),
            "use distinct method folder names, excluding program and text")
    rows, historical_refs = observations(arms, root)
    summary, contrasts, routes, strata, terminal = [], [], [], [], []
    groups = defaultdict(list)
    for r in rows:
        for panel in ("all", r["panel"]):
            groups[r["benchmark"], panel].append(r)
    for (game, panel), sample in sorted(groups.items()):
        group = dict(benchmark=game, panel=panel, planned_openings=len({r["opening_sha256"] for r in sample}))
        if panel == "all":
            for a in (methods[0], "program"):
                terminal.extend(dict(benchmark=game, **t) for t in endings(sample,a))
        refs = [] if panel == "all" else [h for h in historical_refs if any(h in r for r in sample)]
        for a in [*arms, *refs]:
            summary.append({**group, **coverage(sample, a)})
        for a in (*methods, "program"):
            for b in (["text", *refs] if a == "program" else ["program", "text", *methods[:1], *refs]):
                if a == b:
                    continue
                contrasts.append({**group, **compare(sample, a, b)})
                if panel == "all" and a == methods[0] and b in ("text","program"):
                    for value, part in sensitivity(sample, a, b).items():
                        strata.append(dict(benchmark=game, field="sensitivity", value=value, **compare(part, a, b)))
                    for column in ("other_roles","evaluated_seat"):
                        for value in sorted({r[column] for r in sample}):
                            part = [r for r in sample if r[column]==value]
                            strata.append(dict(benchmark=game, field=column, value=value, **compare(part, a, b)))
                if b not in refs:
                    contrasts.append({**group, **compare(sample, a, b, common=arms)})
                if b in ("program", "text"):
                    shards = defaultdict(list)
                    for r in sample:
                        if r[a] is not None and r[b] is not None:
                            shards[r[a+"_route"], r[b+"_route"]].append(r)
                    for (ra, rb), part in sorted(shards.items()):
                        routes.append({**group, "arm_route": ra, "ref_route": rb, **compare(part, a, b)})
    return dict(scores=rows, summary=summary, paired=contrasts, routes=routes, strata=strata, endings=terminal)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--arms", nargs="+", default=["full","main","intent","scope"], help="First method also serves as a reference for later variants")
    p.add_argument("--export", action="store_true", help="Write scores, summary, paired and routes CSVs next to this script")
    args = p.parse_args()
    result = tables(args.arms)
    for row in result["summary"]:
        if row["panel"] == "all":
            print(row["benchmark"], row["arm"], f'{row["scored"]}/{row["conditions"]}', row["opening_mean"])
    for row in result["paired"]:
        if row["sample"] == "pairwise" and row["paired"] and (row["panel"] == "all" or row["ref"] == "text"):
            print(row["benchmark"], row["panel"], row["arm"], "-", row["ref"],
                  row["paired"], row["delta"], (row["low95"], row["high95"]))
    if args.export:
        for name, rows in result.items():
            columns = dict.fromkeys(k for r in rows for k in r)
            if name == "routes" and not rows:
                columns = dict.fromkeys(["benchmark", "panel", "planned_openings", "arm_route", "ref_route",
                                         *compare([], "main", "program")])
            with (HERE/(name+".csv")).open("w", encoding="utf8", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


if __name__ == "__main__":
    main()
