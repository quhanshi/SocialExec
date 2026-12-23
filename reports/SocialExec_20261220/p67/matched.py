"""Compare three fixed programs to the same text episodes without multiplying the text sample."""
from __future__ import annotations

from collections import defaultdict
from statistics import fmean

from reports.SocialExec_20261220.p66.core import save_table
from .analysis import compare, exported
from .design import GAMES, HERE, OTHERS
from .paired import bootstrap, summarize


def matched(entries, cases):
    """Secondary for P65/R18. 'p66' in paired.summarize is the left-hand score."""
    index = {(r["pair"], r["arm"]): r for r in entries}
    assert len(index) == len(entries)
    blocks = defaultdict(list)
    for c in cases:
        t = c["task"]
        k = t["pair_key"]
        if (k, "text") not in index:
            continue
        assert c["wave"] and c["panel"] == "new"
        ref = index[k, "text"]
        assert ref["opening"] == t["opening_sha256"]
        for arm in ("p66", "p65", "r18"):
            candidate = index[k, arm]
            assert candidate["opening"] == ref["opening"]
            row = dict(game=t["benchmark"], item=t["item_id"], p66=candidate["score"],
                       reference=ref["score"], delta=candidate["score"] - ref["score"],
                       p66_steps=len(candidate["moves"]), ref_steps=len(ref["moves"]))
            phase = "core" if c["wave"] == "core" else "expanded"
            for name in (phase, "all_paid"):
                blocks[t["benchmark"], name, arm].append(row)
    result = []
    for g in GAMES:
        for panel in ("core", "expanded", "all_paid"):
            for arm in ("p66", "p65", "r18"):
                group = blocks.get((g, panel, arm))
                if group:
                    stats, _ = summarize(group)
                    result.append(dict(game=g, panel=panel, arm=arm, mean=stats.pop("p66"),
                                       text=stats.pop("reference"), **stats))
    return result


def transfer(pairs):
    """Within one initial state compare the program margin on new peers to that on familiar peers."""
    output = []
    for game in GAMES:
        for arm in ("p65", "r18"):
            conditions = defaultdict(dict)
            for r in pairs:
                if r["game"] == game and r["comparator"] == arm:
                    key = (r["item"], r["seat"], r["repeat"], r["seed"])
                    assert r["other"] not in conditions[key]
                    conditions[key][r["other"]] = (r["family"], r["delta"])
            if not conditions:
                continue
            buckets = defaultdict(list)
            for (item, *_), peers in sorted(conditions.items()):
                assert set(peers) == set(OTHERS[game])
                familiar, new = ([v for tag, v in peers.values() if tag == family]
                                 for family in ("familiar", "transfer"))
                assert len(familiar) == 2 * len(new) and new
                buckets[item].append((fmean(familiar), fmean(new)))
            assert len({len(v) for v in buckets.values()}) == 1
            fixed = [fmean(x for x, _ in bucket) for bucket in buckets.values()]
            changed = [fmean(y for _, y in bucket) for bucket in buckets.values()]
            shifts = [b - a for a, b in zip(fixed, changed, strict=True)]
            low, high = bootstrap(tuple((x, 1) for x in shifts), game)
            output.append(dict(game=game, comparator=arm, clusters=len(buckets), blocks=len(conditions),
                               familiar=fmean(fixed), transfer=fmean(changed), shift=fmean(shifts),
                               low=low, high=high, shift_positive=sum(x > 0 for x in shifts),
                               shift_zero=shifts.count(0), shift_negative=sum(x < 0 for x in shifts)))
    return output


def main():
    entries, cases = exported()
    rows = matched(entries, cases)
    save_table(HERE / "matched.csv", rows)
    pairs, _ = compare(entries, cases)
    save_table(HERE / "transfer.csv", transfer(pairs))
    for r in rows:
        if r["panel"] == "all_paid":
            print(r["game"], r["n"], r["arm"], round(r["mean"], 3), round(r["delta"], 3))


if __name__ == "__main__":
    main()
