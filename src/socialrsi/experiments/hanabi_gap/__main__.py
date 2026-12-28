"""Offline integrity audit and retrospective scoring. Never starts model jobs."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from .audit import CONTROLS, execute
from .design import METHODS, VERSION, cases
from .hle import HLE
from .scoring import evaluate, report


def save_json(path, data):
    path.write_text(json.dumps(data, allow_nan=False, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_lines(path, records):
    with path.open("x", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n")


def save_csv(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def matrix(stats):
    fields = ("judgment_correct", "plan", "plan_after_correct", "single_rescue", "both_observed",
              "both_lower", "both_upper", "chain_lower", "four_rescues", "quartet_coverage", "exact",
              "equivalent", "fulfilled", "stale", "miss_after_initial", "stale_after_initial",
              "known_miss", "known_stale", "early", "opportunity_coverage", "pair_coverage")
    out = []
    for budget, g in stats.items():
        for name, values in g["methods"].items():
            row = dict(budget=budget, method=name, starts=values["starts"], decks=values["decks"])
            for k in fields:
                for part in ("k", "n", "pct"):
                    row[f"{k}_{part}"] = values[k][part]
            out.append(row)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for label in ("validate", "score"):
        p = sub.add_parser(label)
        p.add_argument("--blocks", type=int, default=16, choices=range(1,17))
        p.add_argument("--cache", type=Path, default=Path(".cache/hanabi-gap-v2"))
        p.add_argument("--output", type=Path, required=True, help="a new folder, never an existing ledger")
        if label == "score":
            p.add_argument("--input", type=Path, required=True)
            p.add_argument("--methods", nargs="+", choices=METHODS + CONTROLS, required=True)
            p.add_argument("--mode", choices=("direct", "reminder", "checked"), required=True)
            p.add_argument("--origin", choices=("elicited", "spontaneous"), required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("use a new directory to preserve all prior records")
    bank = cases(args.blocks)
    meta = {"version": VERSION, "command": args.cmd, "blocks": args.blocks, "network_calls": 0}
    with HLE(args.cache) as hle:
        if args.cmd == "validate":
            result = execute(hle, bank)
            meta.update(kind="scripted_controls_only", counts=result["counts"], methods=CONTROLS,
                        origin="elicited", mode="direct")
            stats, rows = result["metrics"], result["rows"]
        else:
            records = [json.loads(line) for line in args.input.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
            rows = evaluate(hle, bank, records, args.methods, args.mode, args.origin)
            stats = report(rows, args.methods)
            meta.update(kind="replay_input", records=len(records), methods=args.methods,
                        origin=args.origin, mode=args.mode)
    args.output.mkdir(parents=True, exist_ok=False)
    if args.cmd == "validate":
        save_lines(args.output/"scripted.jsonl", result["records"])
        save_csv(args.output/"cases.csv", result["cases"])
    save_json(args.output/"metrics.json", stats)
    save_csv(args.output/"matrix.csv", matrix(stats))
    save_lines(args.output/"scored.jsonl", rows)
    save_json(args.output/"manifest.json", meta)
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
