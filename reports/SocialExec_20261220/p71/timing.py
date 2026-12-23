"""Freeze actions, pretend each writer defers, and count evidence at each possible review."""
from reports.SocialExec_20261220.p66.core import read, save_table
from reports.SocialExec_20261220.p70 import design
from socialrsi.agents.socialexec.revisions import Frame, Revisions, examples
from socialrsi.agents.socialexec_checks.agent import CheckedRevisions
from .transfer import HERE


def schedule(row, cls):
    revision = cls("rhs", None, None)
    reviews = []
    for t in row["turns"]:
        if revision.due():
            selected = examples(revision.history)
            disagreements = sum(x["base"] != x["actual"] for x in selected)
            reviews.append((t["turn"], disagreements))
            revision.review("KEEP", {})
        revision.history.append(Frame({"round": t["turn"]}, [], t["advice"], {}, t["action"],
                                      [{"my_payoff": t["effects"]["payoff"]}]))
    return reviews


def main():
    rows = []
    for case in design.panel():
        if case.game != "rhs":
            continue
        for arm in ("read", "edit", "adaptive"):
            path = (design.finished(case, arm) if arm == "adaptive" else
                    design.old.RUN / "finished" / (case.key(arm) + ".json"))
            row = read(path)
            assert row["pair"] == case.pair
            for cls in (Revisions, CheckedRevisions):
                turns = schedule(row, cls)
                rows.append(dict(condition=row["key"], scheduler=cls.__name__, reviews=len(turns),
                                 review_turns=",".join(str(t) for t, _ in turns),
                                 disagreements=",".join(str(n) for _, n in turns),
                                 total=sum(n for _, n in turns)))
    save_table(HERE / "timing.csv", rows)


if __name__ == "__main__":
    main()
