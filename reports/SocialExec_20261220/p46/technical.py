"""One isolated transport check for the incomplete b30 pair. No score replacement."""
import argparse
import os
from pathlib import Path

from .run import HERE, ROOT, directory, rows, check, read, locked, p, planned, manifest, preview, live, sha256_file

FOLDER = ROOT / "runs/ct/ct_strata_p46_04_transport"


def original():
    locked()
    row = rows(HERE / "pilot.csv")[-1]
    src = directory(row["slot"])
    ps = read(src / "progress.json")
    errs = list(p.read_jsonl(src / "attempt_errors.jsonl"))
    reqs = list(p.read_jsonl(src / "requests.jsonl"))
    check(row["item"] == "ct_b30" and ps["state"] == "incomplete" and ps["completed"] == 0
          and ps["errors"] == len(errs) == 2 and all(e["error_type"] == "StreamInterruptedError" for e in errs)
          and not list((src / "transcripts").glob("*.json")) and all(q["turn_idx"] == 1 for q in reqs)
          and len({q["record_key"] for q in reqs if not q["ok"] and q["status_code"] == 200}) == 2,
          "only a pair with two pre-decision transport interruptions can be checked")
    return row, src


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    row, src = original()
    if any((FOLDER / f).exists() for f in ("frozen_manifest.json", "episodes.jsonl", "requests.jsonl")):
        print("Transport check already launched, no more calls.")
        return
    os.environ["SOCIALEXEC_STREAM"] = "0"
    tasks = planned(row)
    m = manifest(row, tasks)
    old = read(src/"preview_manifest.json")
    old_hashes = old["extra"].pop("opening_hashes")
    check(m == old, "original protocol changed")
    m["transport_streaming"] = False
    m["extra"].update(technical_only=True, original_requests=sha256_file(src/"requests.jsonl"))
    for f in (Path(__file__), HERE/"TECHNICAL.md"):
        m["hashes"][f.resolve().relative_to(ROOT).as_posix()] = sha256_file(f)
    if not args.live:
        preview(FOLDER, tasks, m)
    check(read(FOLDER/"openings.json") == read(src/"openings.json") and
          read(FOLDER/"preview_manifest.json")["extra"]["opening_hashes"] == old_hashes, "opening mismatch")
    if args.live:
        live(FOLDER, tasks, m)


if __name__ == "__main__":
    main()
