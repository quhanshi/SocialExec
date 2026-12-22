"""Run a single registered policy in order. Stop on the first nonpositive paired comparison."""
import argparse
import os

from .run import BASE, SIZES, STUDY, arm_for, check, launch, read
from .scoring import compare, passed
from .verify import CACHE, verify, verified

ORDER = ("added_ct", "original_ct", "added_rhs", "original_rhs", "added_hanabi", "original_hanabi")


def evaluate(name, live=False):
    check(arm_for(name) == "SD", "Expected candidate")
    check(set(ORDER)==set(SIZES), "Missing comparison")
    for b in ORDER:
        verified(BASE,b)
    groups = []
    for b in ORDER:
        progress = STUDY / name / b / "progress.json"
        done = progress.exists() and read(progress)["state"]=="completed"
        if not done:
            if not live:
                print("Pending",name,b,flush=True)
                return
            check(launch(name,b,True), "Batch interrupted")
        if not (CACHE/name/(b+".json")).exists():
            verify(name,b)
        g,_,_ = compare(name,b)
        groups.append(g)
        print(name,b,g["pairs"],"paired delta",g["delta"],"lead",g["lead"],flush=True)
        if not g["lead"]:
            print("Candidate missed the criterion. Do not re-run.",flush=True)
            return
    check(passed(groups), "Not all positive under the same policy")
    print(name, "all six verified comparisons positive",flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate")
    cli.add_argument("--live",action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    evaluate(args.candidate, args.live)
