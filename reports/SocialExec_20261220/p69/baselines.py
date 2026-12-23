"""Optional read-only comparison with the completed P68 pilot. No model or engine calls."""
from __future__ import annotations

from collections import defaultdict
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p68 import plan, report
from socialrsi.runtime.storage import read_jsonl
from .analyze import compare
from .design import ARMS, HERE, RUN, panel, read


def pilot(root):
    tasks = plan.schedule()[:plan.PILOT]
    expected = {t.record_key: t for t in tasks}
    sealed = read(root / "frozen_manifest.json")
    assert sealed["extra"]["p67_export"] == plan.EXPORT
    assert sealed["extra"]["pilot_keys"] == list(expected)
    assert sealed["tasks"][:plan.PILOT] == [t.manifest_entry() for t in tasks]
    done = {}
    for row in read_jsonl(root / "episodes.jsonl"):
        key = row["record_key"]
        if key not in expected or row.get("error") is not None:
            continue
        task = expected[key]
        assert key not in done and all(row.get(k) == v for k, v in task.manifest_entry().items())
        audit = report.verify_trace(root, row)
        done[key] = (task, row["primary_score"], audit["fallbacks"])
    assert set(done) == set(expected)
    return [done[k] for k in expected]


def contrasts(pairs, rows):
    live = {p["pair"]: p for p in pairs}
    groups = defaultdict(list)
    for t, score, fallback in rows:
        groups[t.benchmark, t.arm_alias].append((live.get(t.pair_key), score, fallback))
    for (game, method), entries in sorted(groups.items()):
        valid = [(p, s, f) for p, s, f in entries if p and s is not None]
        record = dict(game=game, method=method, registered=len(entries),
                      scored=sum(s is not None for _, s, _ in entries), paired=len(valid),
                      fallback_games=sum(f > 0 for _, _, f in valid))
        if valid:
            record["baseline"] = mean(s for _, s, _ in valid)
            for arm in ("text", "direct", *ARMS):
                d = [p[arm] - s for p, s, _ in valid]
                record[arm] = mean(p[arm] for p, _, _ in valid)
                record[arm + "_delta"] = mean(d)
                record[arm + "_wtl"] = f"{sum(x > 0 for x in d)}/{d.count(0)}/{sum(x < 0 for x in d)}"
        yield record


if __name__ == "__main__":
    assert read(RUN / "progress.json")["state"] in ("stopped", "completed")
    _, pairs, _, _ = compare(panel())
    data = list(contrasts(pairs, pilot(RUN.parent / "socialexec_p68")))
    save_table(HERE / "baselines.csv", data)
    print("Verified", sum(r["registered"] for r in data), "P68 pilot logs. Matched",
          sum(r["paired"] for r in data), "against P69.")
