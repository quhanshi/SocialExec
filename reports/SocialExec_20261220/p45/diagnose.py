"""Post-hoc ranking diagnostic. Uses no native outcomes until the final join, never submits a move."""
import csv
from fractions import Fraction
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def records(name):
    with (HERE / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def scores(candidates, prior):
    """For this diagnostic only, hold unsupported means fixed as history weight varies."""
    counts = {x["kind"]: x["counts"] for x in prior}
    values = {}
    for r in candidates:
        move = r["action"]
        kind = json.loads(move)["action_type"]
        assumptions = json.loads(r["scenarios"], parse_float=Fraction)
        u = {reply: v for reply, _, v in assumptions}
        start = sum(prob * v for _, prob, v in assumptions)
        if start != Fraction(r["expected"]):
            raise ValueError("inexact source expectation")
        end = start
        if kind in counts:
            h = counts[kind]
            end = sum(Fraction(n, sum(h.values())) * u[k] for k, n in h.items())
        values[move] = start, end
    return values


def envelope(values):
    """A line wins on the intersection of its pairwise affine inequalities on [0,1]."""
    for move, (start, end) in values.items():
        left, right = Fraction(0), Fraction(1)
        for a, b in values.values():
            gap, slope = start - a, (end - start) - (b - a)
            if slope > 0:
                left = max(left, Fraction(-gap, slope))
            elif slope < 0:
                right = min(right, Fraction(-gap, slope))
            elif gap < 0:
                left, right = Fraction(1), Fraction(0)
                break
        if left <= right:
            yield move, left, right


def main():
    from reports.SocialExec_20261220.audit import csv_report
    prior = json.loads((HERE / "replay.json").read_bytes())["hanabi"]["prior_counts"]
    values = scores(records("../p43/d06/comparisons.csv"), prior)
    leaders = list(envelope(values))
    outcomes = {x["action"]: x for x in records("../p43/d06/offline_alternatives.csv")}
    result = [dict(action=move, weight_min=str(left), weight_max=str(right),
                   original=float(values[move][0]), endpoint=float(values[move][1]),
                   life_delta=outcomes[move]["life_delta"], critical=outcomes[move]["critical"])
              for move, left, right in leaders]
    csv_report(HERE / "ranking.csv", result)
    print([(x["action"], x["weight_min"], x["weight_max"], x["life_delta"]) for x in result])


if __name__ == "__main__":
    main()
