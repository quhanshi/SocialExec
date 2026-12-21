"""Rerun the same registered program and verify that only the optional stress lines differ."""
from pathlib import Path

from reports.SocialExec_20261220.p44 import replay as baseline

HERE = Path(__file__).resolve().parent


def main():
    old = baseline.read(baseline.HERE / "replay.json")["hanabi"]
    fresh = baseline.hand(stress=True)
    for key in old.keys() - {"with_history", "next_receipt"}:
        baseline.check(fresh[key] == old[key], "unintended change in " + key)
    for k in ("with_history", "next_receipt"):
        baseline.check(fresh[k].startswith(old[k] + "\nSensitivity only.") and len(fresh[k]) <= 1230,
                       "changed prior rows or truncated result")
    baseline.p.save_snapshot(HERE / "replay.json", {"hanabi": fresh})
    print(fresh["with_history"][len(old["with_history"]):])


if __name__ == "__main__":
    main()
