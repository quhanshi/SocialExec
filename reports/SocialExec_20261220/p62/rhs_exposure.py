"""Exploratory one-step exposure check. No changes to R17 or to subsequent histories."""
from __future__ import annotations

import csv
from collections import defaultdict
from math import fsum, isclose

from reports.SocialExec_20261220.p60.verify import write
from reports.SocialExec_20261220.p61 import diagnose
from socialrsi.agents.social_tom.deliberation.consequences import Exposure, sequential_scores

from .analyze import verified
from .rhs_signal import BATCHES
from .run import HERE, SOURCE_INPUTS, check, p, prev, read, reference, sha256_file


class Majority:
    """Estimate the focal bit from the last public action pair, then score that estimate after reveal."""

    def __init__(self):
        self.counts = defaultdict(lambda: [1, 1])
        self.last = None
        self.net = 0
        self.errors = []

    def predict(self):
        if self.last is None:
            return None
        n0, n1 = self.counts[self.last]
        return int(n1 > n0) if n0 != n1 else None

    def public_alternative(self):
        common = self.predict()
        if common is None or self.net == 0:
            return None
        return common if self.net > 0 else 1 - common

    def reveal(self, mine, theirs, payoff):
        if self.last is not None:
            counts = self.counts[self.last]
            self.errors.append((counts[1] / sum(counts) - mine) ** 2)
            direction = self.predict()
            if direction is not None:
                self.net += payoff if direction == mine else -payoff
            counts[mine] += 1
        self.last = mine, theirs


def inspect(game, steps, displayed):
    """Score each proposed one-bit alternative on the original simultaneous round only."""
    tracker, public = Majority(), []
    totals = dict(follow=[], depart=[], tie=[], raw_changes=[], guarded_changes=[])
    majority_payoffs = []
    for i, step in enumerate(steps, 1):
        majority = tracker.predict()
        candidate = tracker.public_alternative()
        exact = Exposure(dict(role=game["seat"], round_history=public)).consensus
        # The remainder scores a frozen suggestion. Conditional means never enter the tracker.
        mine, theirs, score, expected = (step[k] for k in ("action", "opponent", "payoff", "expected"))
        check(step["decision"] == i and score == (1 if (mine == theirs) == (game["seat"] == "seeker") else -1)
              and -1 <= expected <= 1, "Invalid RHS outcome")
        if displayed is not None:
            check(displayed[i]["predicted"] == exact and displayed[i]["final"] == mine
                  and displayed[i]["actual"] == theirs, "Displayed signal drift")
        relation = "tie" if majority is None else "follow" if majority == mine else "depart"
        totals[relation].append((score, expected))
        if majority is not None:
            majority_payoffs.append(expected if majority == mine else -expected)
        if candidate is not None and candidate != mine:
            # The two actions always have opposite payoffs against one and the same reveal.
            totals["raw_changes"].append((-2 * score, -2 * expected))
            if exact is None:
                totals["guarded_changes"].append((-2 * score, -2 * expected))
        tracker.reveal(mine, theirs, score)
        public.append(dict(my_choice=mine, opponent_choice=theirs))
    check(len(public) == 50 and sum(x["payoff"] for x in steps) == game["score"]
          and isclose(fsum(x["expected"] for x in steps), game["rhs_expected"], abs_tol=1e-8)
          and round(fsum(tracker.errors) / len(tracker.errors), 4) == sequential_scores(public, "my_choice"),
          "Exposure score mismatch")
    summary = dict(majority_observed=tracker.net, majority_expected=fsum(majority_payoffs))
    for field, values in totals.items():
        summary[field] = len(values)
        summary[field + "_observed"] = sum(x for x, _ in values)
        summary[field + "_expected"] = fsum(y for _, y in values)
    return {**{k: game[k] for k in ("batch", "arm", "item", "seed", "seat", "other")}, **summary}


def old_panel():
    """Check the unchanged diagnostic against P61. Keep those rows separate from current results."""
    with SOURCE_INPUTS.open(encoding="utf-8-sig", newline="") as f:
        line, = (x for x in csv.DictReader(f) if x["arm"] == "SD2" and x["batch"] == "interactive")
    root = prev.STUDY / "SD2/interactive"
    check(sha256_file(root / "episodes.jsonl") == line["episodes_sha256"], "P61 games changed")
    keys = reference("rhs", "SD")["keys"]
    for row in p.read_jsonl(root / "episodes.jsonl"):
        if row["benchmark"] != "rhs":
            continue
        trace = read(root / row["trace"])
        check(trace["record_key"] == row["record_key"] and row["record_key"] in keys, "Wrong P61 episode")
        game = dict(batch="p61", arm="SD", item=row["item_id"], seed=row["env_seed"],
                    seat=row["evaluated_seat"], other=row["other_roles"], score=row["primary_score"])
        steps = list(diagnose.strategic(row, trace, game))
        game["rhs_expected"] = fsum(x["expected"] for x in steps)
        yield inspect(game, steps, {x["decision"]:x for x in diagnose.pattern_checks(row, trace)})


def main():
    rows = []
    for b in BATCHES:
        for r in verified(b)["records"]:
            shown = {x["decision"]: x for x in r["extra"]} if r["game"]["arm"] == "SD" else None
            rows.append(inspect(r["game"], r["detail"], shown))
    rows.extend(old_panel())
    check(len(rows) == len({(x["batch"],x["arm"],x["seed"],x["seat"],x["other"]) for x in rows}) == 42,
          "Unexpected panels")
    write(HERE / "rhs_exposure.csv", rows)
    for opponent in ("WSLS", "ToM2"):
        for seat in ("seeker", "hider"):
            group = [r for r in rows if r["batch"] != "p61" and r["arm"] == "SD"
                     and r["seat"] == seat and r["other"] == opponent]
            print(opponent, seat, len(group), "games", {k: round(fsum(r[k] for r in group),3) for k in
                  ("majority_expected", "raw_changes", "raw_changes_expected", "guarded_changes",
                   "guarded_changes_observed", "guarded_changes_expected")})


if __name__ == "__main__":
    main()
