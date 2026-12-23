"""Build a local, network-independent view from the verified all-arm intersection."""
import csv
from collections import defaultdict
from datetime import datetime
from math import isclose
import json
from pathlib import Path
from refresh import GROUPS, common

HERE = Path(__file__).resolve().parent


def read(name):
    with (HERE / "full" / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def prepare(episodes, summaries):
    batches = {Path(d).name: k for k, paths in GROUPS.items() for d in paths}
    all_runs = defaultdict(list)
    for row in episodes:
        all_runs[row["run"]].append(row)
    result = {}
    for run, rows in all_runs.items():
        names, complete, total = common(rows)
        partners = sorted({r["partner"] for r in rows})
        planned = {p: len({r["pair_key"] for r in rows if r["partner"] == p}) for p in partners}
        if sum(planned.values()) != total:
            raise ValueError("Inconsistent partner assignment")
        groups = []
        for g in complete:
            for k in ("partner", "item_id", "seat", "repeat"):
                if len({r[k] for r in g.values()}) != 1:
                    raise ValueError("Incompatible paired observations")
            first = g[names[0]]
            groups.append(dict(item=first["item_id"], partner=first["partner"],
                               cells={a: [float(r["score"]), int(r["input_tokens"]), int(r["output_tokens"])]
                                      for a, r in g.items()}))
        result[run] = dict(batch=batches[run], task=rows[0]["benchmark"], arms=names,
                           total=total, planned=planned, groups=groups)
    verified = set()
    for record in summaries:
        run, partner, arm = (record[k] for k in ("run", "partner", "arm"))
        sample = [g["cells"][arm] for g in result[run]["groups"] if partner in ("ALL", g["partner"])]
        if len(sample) != int(record["n"]) or not sample:
            raise ValueError("Inconsistent comparison population")
        for i, k in enumerate(("score", "input_tokens", "output_tokens")):
            if not isclose(sum(x[i] for x in sample) / len(sample), float(record[k]), abs_tol=1e-7):
                raise ValueError(f"Disagreement with common_arms.csv for {run} {arm} {k}")
        verified.add((run, partner, arm))
    expected = {(run, p, a) for run, d in result.items() for g in d["groups"]
                for p in ("ALL", g["partner"]) for a in d["arms"]}
    if expected != verified:
        raise ValueError("Missing arm summaries")
    return list(result.values())


def main():
    values = prepare(read("episodes"), read("common_arms"))
    stamp = datetime.fromtimestamp((HERE / "full/episodes.csv").stat().st_mtime).astimezone()
    data = json.dumps(dict(stamp=stamp.strftime("%Y-%m-%d %H:%M"), rows=values),
                      ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    source = (HERE / "dashboard.template.html").read_text(encoding="utf-8")
    if source.count("__SOCIAL_EXEC_DATA__") != 1:
        raise ValueError("Missing data placeholder")
    (HERE / "dashboard.html").write_text(source.replace("__SOCIAL_EXEC_DATA__", data), encoding="utf-8")
    print("Verified", len(values), "runs,", sum(len(d["groups"]) for d in values), "fully matched conditions")


if __name__ == "__main__":
    main()
