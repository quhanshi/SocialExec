"""Gemini host utility. Stage only one visible prefix in a NEW export directory.

Run on the host's own extracted package. Never execute participant code here.
"""
from pathlib import Path
import argparse
import shutil


CASES = ("01", "02", "03", "04")


def prepare(case, turn, target):
    root = Path(__file__).resolve().parent
    source = root / "HOST" / "inputs" / case / turn
    if case not in CASES or turn not in ("1", "2") or not source.is_dir():
        raise ValueError("Unknown case or turn")
    target.mkdir(parents=True, exist_ok=False)
    if turn == "1":
        shutil.copytree(root / "lib", target / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        # No network or installation. Python finds w from the same directory as the script.
        (target / "w.py").write_text("# See lib/w/__init__.py and lib/guide.md.\nfrom lib.w import *\n", encoding="utf-8")
    for name in ("context.json", "history.json", "events.jsonl", "task.md", "transcript.txt"):
        shutil.copyfile(source / name, target / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CASES)
    parser.add_argument("turn", choices=["1", "2"])
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    prepare(args.case, args.turn, args.target)
