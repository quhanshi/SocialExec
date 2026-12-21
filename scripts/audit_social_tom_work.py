"""Build offline workspace, focal token and complete-pair tables for Social-ToM runs."""
import argparse
from pathlib import Path

from socialrsi.analysis.social_tom_summary import _write_csv
from socialrsi.analysis.social_tom_work import audit_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="Directories containing frozen_manifest.json")
    parser.add_argument("--out", type=Path, required=True, help="Separate output directory")
    args = parser.parse_args()
    if len({run.resolve() for run in args.runs}) != len(args.runs):
        parser.error("Duplicate input run")
    if any(args.out.resolve().is_relative_to(run.resolve()) for run in args.runs):
        parser.error("Choose an output directory outside the source runs")
    tables = {"arms": [], "turns": [], "scores": []}
    for run in args.runs:
        for name, rows in audit_run(run).items():
            tables[name].extend(rows)
    for name, rows in tables.items():
        _write_csv(args.out / f"{name}.csv", rows, list(rows[0]) if rows else [])
    for row in tables["arms"]:
        print(f"{row['run']} {row['arm_alias']}  pairs {row['complete_pairs']}/{row['planned_pairs']}"
              f"  mean {row['paired_score_mean']}  turns {row['turns']}  calls {row['model_calls']}")


if __name__ == "__main__":
    main()
