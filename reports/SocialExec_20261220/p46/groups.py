"""Define historical high/low sets from P3/P4 Text outcomes only. No model calls."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.ceiling.base_full import audit_batch
from reports.SocialExec_20261220.p35.run import ROOT, MODEL, EFFORT, check, read, sha256_file

HERE = Path(__file__).resolve().parent
GAMES = ("ct", "hanabi", "rhs")
SIDES = ("low", "high")
SOURCE = HERE.parent / "ceiling/base_full.csv"


def rows(file):
    with file.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def identify(row):
    return row["benchmark"], row["item"], row["seat"], row["other"], int(row["env_seed"])


def block(row):
    return row["benchmark"], row["seat"], row["other"]


def rank(values):
    groups = defaultdict(list)
    for r in values:
        groups[block(r)].append(r)
    result = []
    for key in sorted(groups):
        pool = groups[key]
        n = len(pool) // 3
        check(n and len(set(map(identify, pool))) == len(pool), "insufficient distinct conditions")
        counts = Counter(r["mean"] for r in pool)
        cut = {}
        picked = {}
        for side, sign in zip(SIDES, (1, -1)):
            order = sorted(pool, key=lambda r: (sign*r["mean"], r["item"]))
            cut[side] = order[n-1]["mean"]
            for i, rec in enumerate(order[:n], 1):
                picked[identify(rec)] = (side, i)
        for r in sorted(pool, key=identify):
            side, pos = picked.get(identify(r), ("middle", None))
            if cut["low"] >= cut["high"]:
                side, pos = ("flat" if len(counts) == 1 else "overlap"), None
            result.append(dict(**r, group=side, rank=pos, tied=counts[r["mean"]], n_in_block=len(pool)))
    return result


def sample(grouped):
    """Choose from the frozen lists without reading validation or any workspace outcome."""
    used, selected = set(), []
    for seat, other in (("P0", "ToM0"), ("P1", "ToM1")):
        for side in SIDES:
            unit = [r for r in grouped if block(r) == ("ct", seat, other) and r["group"] == side
                    and r["item"] not in used]
            check(unit, "no unused CT board")
            chosen = min(unit, key=lambda r: int(r["rank"]))
            selected.append(chosen)
            used.add(chosen["item"])
    return [dict(**selected[j], slot=i, first_arm="A" if i <= 2 else "SocialExecV4.5")
            for i, j in enumerate((0, 3, 1, 2), 1)]


def selection():
    raw = rows(SOURCE)
    check(len(raw) == 120, "incomplete source")
    scores = []
    for game in GAMES:
        units = []
        for phase in ("P3", "P4"):
            historical = audit_batch(game, phase, {})
            published = {identify(r)[1:]: int(r["score"]) for r in raw
                         if r["benchmark"] == game and r["batch"] == phase}
            check({k: r["score"] for k, r in historical.items()} == published, "selection source drift")
            units.append(published)
        a, b = units
        check(a.keys() == b.keys(), "P3/P4 require matched openings")
        for k in sorted(a):
            item, seat, other, seed = k
            scores.append(dict(benchmark=game, item=item, seat=seat, other=other, env_seed=seed,
                               p3=a[k], p4=b[k], mean=(a[k]+b[k])/2))
    return rank(scores)


def locked():
    manifest = read(HERE / "selection.json")
    for name, expected in manifest["sha256"].items():
        check(sha256_file(ROOT / name) == expected, "changed frozen input " + name)
    return manifest


def main():
    if (HERE / "selection.json").exists():
        locked()
        print("Existing P46 selection verified, no changes.")
        return
    result = selection()
    pilot = sample(result)
    for side in SIDES:
        chosen = [r for r in result if r["group"] == side]
        print(side, Counter(r["benchmark"] for r in chosen))
        csv_report(HERE / (side + ".csv"), chosen)
    csv_report(HERE / "all.csv", result)
    csv_report(HERE / "pilot.csv", pilot)
    check(len(result) == 60 and len(pilot) == 4, "selection size")
    files = [SOURCE, Path(__file__), HERE / "PLAN.md", *(HERE / (name + ".csv") for name in (*SIDES, "all", "pilot"))]
    record = dict(model=MODEL, effort=EFFORT, split="screen", rank_sources=["P3", "P4"],
                  sha256={x.resolve().relative_to(ROOT).as_posix(): sha256_file(x) for x in files})
    with (HERE / "selection.json").open("x", encoding="utf8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    print("P46 list", sha256_file(HERE / "selection.json"))


if __name__ == "__main__":
    main()
