"""Paired comparisons from the exported package. Never pool different native score scales."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
from statistics import fmean

from reports.SocialExec_20261220.p66.core import save_table
from .design import GAMES, HERE, OTHERS, P66, WAVES, design, frozen, read, sha256_file, table
from .paired import summarize
from .world import history

REGULAR = {"ct": 2, "rhs": 2, "hanabi": 4}


def exported():
    manifest = read(HERE / "export.json")
    assert all(sha256_file(HERE / n) == code for n, code in manifest["files"].items())
    entries = [json.loads(l) for l in (HERE / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert manifest["size"] == len(entries) and manifest["decisions"] == sum(len(x["moves"]) for x in entries)
    return entries, design()["local_rows"] + history()


def feature(game, rec):
    vals = dict(score=rec["score"], end=rec["end"], steps=len(rec["moves"]))
    if game == "rhs":
        values = [x["payoff"] for x in rec["info"]]
        assert len(values) == 50 and sum(values) == rec["score"]
        vals.update(first10=sum(values[:10]), last40=sum(values[10:]))
    elif game == "ct":
        vals["deals"] = int(rec["end"] == "deal_accepted")
        vals["no_choice"] = int(not rec["moves"])
        vals["last"] = rec["moves"][-1]["action"] if rec["moves"] else "none"
    else:
        actions = Counter(x["action_type"] for x in rec["moves"])
        lost = sum(x["misfire"] for x in rec["info"])
        critical = sum(x["critical"] for x in rec["info"])
        own = actions["PLAY"] - lost
        busted = rec["end"] == "life_exhausted"
        vals.update(plays=actions["PLAY"], hints=actions["REVEAL_RANK"] + actions["REVEAL_COLOR"],
                    discards=actions["DISCARD"], critical=critical, misfires=lost,
                    exhausted=int(busted), own_plays_scored=own,
                    partner_plays_scored=None if busted else rec["score"] - own)
        assert busted or vals["partner_plays_scored"] >= 0
    return vals


def compare(entries, cases, *, allow_partial=False):
    index = {(x["pair"], x["arm"]): x for x in entries}
    assert len(index) == len(entries)
    pairs, games = [], []
    for c in cases:
        t = c["task"]
        g, k = t["benchmark"], t["pair_key"]
        meta = dict(game=g, panel=c["panel"], batch=c["wave"] or ("archive" if c["panel"] == "archive" else "grid"),
                    item=t["item_id"], seat=t["evaluated_seat"], other=t["other_roles"],
                    seed=t["env_seed"], repeat=t["repeat"], opening=t["opening_sha256"], pair=k)
        family = "archive" if c["panel"] == "archive" else (
            "familiar" if t["other_roles"] in OTHERS[g][:REGULAR[g]] else "transfer")
        meta["family"] = family
        data = {}
        for arm in ("p66", "p65", "r18", "text", "archive"):
            if (k, arm) in index:
                x = index[k, arm]
                assert x["opening"] == meta["opening"]
                assert (arm != "text" or c["wave"]) and (arm != "archive" or c["panel"] == "archive")
                data[arm] = feature(g, x)
                games.append(dict(**meta, arm=arm, **data[arm], moves_sha256=x["moves_sha256"]))
        if "p66" not in data:
            assert allow_partial
            continue
        if not allow_partial:
            assert ("p65" in data and "r18" in data) if c["panel"] == "new" else set(data) == {"p66", "archive"}
        used = data["p66"]
        for arm, ref in data.items():
            if arm == "p66":
                continue
            pairs.append(dict(**meta, comparator=arm, p66=used["score"], reference=ref["score"],
                              delta=used["score"] - ref["score"], p66_end=used["end"], ref_end=ref["end"],
                              p66_steps=used["steps"], ref_steps=ref["steps"]))
    return pairs, games


def partitions(rows):
    ref, = {x["comparator"] for x in rows}
    if ref == "text":
        yield "core", [x for x in rows if x["batch"] == "core"]
        for b in list(WAVES)[1:]:
            yield b, [x for x in rows if x["batch"] == b]
        yield "expanded", [x for x in rows if x["batch"] != "core"]
        yield "all_paid", rows
        yield "with_decision", [x for x in rows if x["p66_steps"] and x["ref_steps"]]
    elif ref == "archive":
        yield "archive", rows
    else:
        yield "grid", rows
    for origin in ("transfer", "familiar"):
        yield origin, [x for x in rows if x["family"] == origin]


def report(rows):
    overview, subgroups, omit = [], [], []
    for g in GAMES:
        for ref in ("text", "archive", "p65", "r18"):
            subset = [x for x in rows if x["game"] == g and x["comparator"] == ref]
            if not subset:
                continue
            for name, group in partitions(subset):
                if not group:
                    continue
                key = dict(game=g, comparator=ref, panel=name)
                results, details = summarize(group)
                overview.append({**key, **results})
                omit.extend({**key, **x} for x in details)
                if name not in ("all_paid", "core", "archive", "grid"):
                    continue
                for field in ("other", "seat"):
                    for value in sorted(set(x[field] for x in group)):
                        sub = [x for x in group if x[field] == value]
                        outcome, _ = summarize(sub)
                        subgroups.append({**key, "by": field, "level": value, **outcome})
    return overview, subgroups, omit


def attribution(games):
    # Raw totals and failure rates. Membership is fixed by matched conditions.
    groups = defaultdict(list)
    matched = {x["pair"] for x in games if x["arm"] == "text"}
    for row in games:
        if row["panel"] == "new":
            pools = [] if row["arm"] == "text" else ["grid", row["family"]]
            if row["pair"] in matched:
                pools.append("all_paid")
                if row["batch"] == "core":
                    pools.append("core")
        else:
            pools = ["archive"]
        for pool in pools:
            groups[row["game"], pool, row["arm"]].append(row)
    output = []
    for (game, pool, arm), values in sorted(groups.items()):
        summary = dict(game=game, panel=pool, arm=arm, n=len(values), mean=fmean(x["score"] for x in values))
        for key in ("steps", "first10", "last40", "deals", "no_choice", "plays", "hints", "discards",
                    "critical", "misfires", "exhausted", "own_plays_scored", "partner_plays_scored"):
            if all(x.get(key) is not None for x in values):
                summary[key] = sum(x[key] for x in values)
        output.append(summary)
    return output


def main():
    entries, cases = exported()
    pairs, games = compare(entries, cases)
    overview, slices, leave = report(pairs)
    save_table(HERE / "games.csv", games)
    save_table(HERE / "pairs.csv", pairs)
    save_table(HERE / "groups.csv", overview)
    save_table(HERE / "subgroups.csv", slices)
    save_table(HERE / "omit.csv", leave)
    save_table(HERE / "mechanisms.csv", attribution(games))
    primary = [r for r in overview if r["panel"] == "core"]
    full = [r for r in overview if r["panel"] == "all_paid"]
    old = {x["game"]: float(x["delta"]) for x in table(P66 / "groups.csv") if x["batch"] == "original"}
    valid = {g: n for g, n in (("ct", 24), ("rhs", 8), ("hanabi", 4))}
    enough = len(primary) == 3 and all(valid[r["game"]] == r["n"] for r in primary)
    frozen(HERE / "summary.json", dict(primary=primary, all_paid=full, p66_original_delta=old,
           all_core_complete=enough, all_core_ahead=enough and all(r["total"] > 0 for r in primary),
           total_games=len(games), total_pairs=len(pairs), decisions=sum(g["steps"] for g in games),
           coverage=dict(Counter(x["comparator"] for x in pairs))))
    for r in overview:
        if r["panel"] in ("core", "all_paid", "grid", "archive"):
            print(r["game"], r["comparator"], r["panel"], r["n"], round(r["delta"], 3), flush=True)


if __name__ == "__main__":
    main()
