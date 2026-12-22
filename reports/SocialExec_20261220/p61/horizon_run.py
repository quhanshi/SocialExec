"""Fresh R17 candidate on the immutable P61 schedule. Uses the same execution and budget checks."""
import argparse
import os

from . import run
from .run import ARMS, HERE, ROOT, STUDY, check, read, sha256_file

REVISION = 17


def manifest(tasks, batch, attempt):
    base = run.manifest(tasks, "SD", batch, attempt)
    for g in base["workspace_by_game"]:
        options = run.workspace_options(ARMS["SD"], control_revision=REVISION, benchmark=g)
        shell = run.ShellWorkspace(episode="manifest", seat="seat", **options).manifest()
        check(shell == base["workspace_by_game"][g], "Changed workspace or action budget")
    base["extra"]["control_revision"] = REVISION
    base["method_notes"][ARMS["SD"]].update(control_revision=REVISION, planning=True)
    for f in (HERE / "horizon_run.py", HERE / f"SD{attempt}" / "PLAN.md"):
        base["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    return base


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batch", required=True, choices=("ct", "interactive"))
    cli.add_argument("--attempt", type=int, default=2, choices=range(2,11))
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    root = STUDY / f"SD{args.attempt}" / args.batch
    tasks = run.schedule("SD", args.batch)
    m = manifest(tasks, args.batch, args.attempt)
    preview = root / "preview_manifest.json"
    if not args.live:
        check(not (root / "frozen_manifest.json").exists(), "Existing live run")
        run.preflight(tasks, m)
        run.p.save_snapshot(preview,m)
        print("Verified", len(tasks), "R17 mock games. No model requests.")
        return 0
    frozen = read(preview)
    m["extra"]["openings"] = frozen["extra"]["openings"]
    check(m == frozen, "Changed since R17 preflight")
    status = run.submit(root, tasks, m)
    print(status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)
    return int(status["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
