"""P63 two registered panels. Each command runs or preflights batches of at most twelve."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re

from reports.SocialExec_20261220.p61 import run as core
from reports.SocialExec_20261220.p62 import run as previous

from reports.SocialExec_20261220.p61.run import ARMS, MODEL, ROOT, check, p, read, sha256_file

HERE = Path(__file__).resolve().parent
STUDY = ROOT / "runs/socialexec_p63"
GAMES = ("ct", "rhs", "hanabi")
PANELS = ("original", "added")
SIZES = {"original_ct": 12, "added_ct": 8, "original_rhs": 6, "added_rhs": 6,
         "original_hanabi": 4, "added_hanabi": 4}
P62 = {"original_ct": ("ct_repeat_a", "ct_repeat_b"), "added_ct": ("ct_dev_a", "ct_dev_b"),
       "original_rhs": ("rhs_repeat",), "added_rhs": ("rhs_new",), "added_hanabi": ("hanabi_dev",)}
BASE = "text"
REVISION = 18


def arm_for(name):
    check(name == BASE or re.fullmatch(r"v[0-9]{2,3}", name), "Use text or a numbered candidate")
    return "A" if name == BASE else "SD"


def schedule(name, batch):
    arm = arm_for(name)
    panel, game = batch.split("_")
    check(batch in SIZES, "Unknown panel")
    if panel == "original":
        tasks = core.schedule(arm, game)
    else:
        tasks = [t for part in P62[batch] for t in previous.schedule(part) if t.arm == ARMS[arm]]
    tasks = sorted(tasks, key=lambda t: (t.item_id, t.evaluated_seat))
    check(len(tasks) == len({t.pair_key for t in tasks}) == SIZES[batch] <= 12, "Changed batch size")
    check(all(t.model == MODEL and t.effort == "low" and t.split in ("screen","offline_dev")
              and t.benchmark == game and t.arm == ARMS[arm] and t.budget_policy.max_tokens_per_call == 32768
              and t.budget_policy.max_total_tokens_per_turn is None for t in tasks), "Treatment drift")
    return tasks


def prior_openings(batch):
    # Check that the new native baseline actually receives the historical native prompts.
    if batch == "original_hanabi":
        return previous.reference("hanabi", "A")["extra"]["openings"]
    return {k:v for part in P62[batch] for k,v in
            read(previous.STUDY / part / "frozen_manifest.json")["extra"]["openings"].items()}


def manifest(name, batch, tasks):
    arm = arm_for(name)
    panel, game = batch.split("_")
    revision = REVISION if arm == "SD" else None
    obj = core.manifest(tasks, arm, game, int(name[1:]) if revision else 1)
    obj.update(experiment_id="workspace/p63", protocol_version="p63_two_panels_v1", split=tasks[0].split)
    obj["extra"].update(panel=panel, candidate=name, batch=batch, control_revision=revision)
    obj["method_notes"][ARMS[arm]]["control_revision"] = revision
    fixed = previous.reference(game, arm)
    check(all(obj[k] == fixed[k] for k in ("model", "effort", "budget", "docker_image_id", "transport_streaming")),
          "Model, engine or limits changed")
    files = [HERE / "PLAN.md", HERE / "run.py", previous.HERE / "run.py", previous.HERE / "PLAN.md"]
    if revision:
        files.append(HERE / name / "PLAN.md")
        check(obj["workspace_by_game"][game] == fixed["workspace_by_game"][game], "Workspace changed")
    obj["hashes"].update({f.relative_to(ROOT).as_posix():sha256_file(f) for f in files})
    obj["extra"]["policy_sha256"] = previous.policy_digest(obj)
    return obj


def archive(obj):
    for k, h in obj["hashes"].items():
        source = ROOT / k
        check(source.resolve().is_relative_to(ROOT.resolve()) and sha256_file(source) == h, "Source changed")
        if not k.startswith("src/socialrsi/agents/social_tom/"):
            continue
        target = STUDY / "sources" / h / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with target.open("xb") as f:
                f.write(source.read_bytes())
        check(sha256_file(target) == h, "Policy snapshot mismatch")


def launch(name, batch, live):
    root = STUDY / name / batch
    tasks = schedule(name, batch)
    preview = root / "preview_manifest.json"
    if (root / "progress.json").is_file() and read(root / "progress.json")["state"] == "completed":
        check(len(p.load_completed_keys(root / "episodes.jsonl")) == len(tasks), "Incomplete finished batch")
        print("complete", name, batch, flush=True)
        return True
    obj = manifest(name, batch, tasks)
    for other in SIZES:
        locked = STUDY / name / other / "preview_manifest.json"
        if locked.exists():
            check(read(locked)["extra"]["policy_sha256"] == obj["extra"]["policy_sha256"],
                  "Use another candidate number when changing the policy")
    if not live:
        check(not (root / "frozen_manifest.json").exists(), "Already started")
        archive(obj)
        core.preflight(tasks, obj)
        if name == BASE:
            prior = prior_openings(batch)
            check(all(prior[k] == v for k,v in obj["extra"]["openings"].items()), "Text opening changed")
        if preview.exists():
            check(read(preview) == obj, "Preflight changed")
        else:
            p.save_snapshot(preview, obj)
        print("Preflight", name, batch, len(tasks), obj["extra"]["policy_sha256"][:12], flush=True)
        return True
    frozen = read(preview)
    obj["extra"]["openings"] = frozen["extra"]["openings"]
    check(frozen == obj, "Changed after preflight")
    if name != BASE:
        check(read(STUDY / BASE / batch / "progress.json")["state"] == "completed", "Finish the baseline first")
    state = core.submit(root, tasks, frozen)
    print(name, batch, state["state"], state["stop_reason"], state["usage"]["requests"], flush=True)
    return state["state"] == "completed"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate")
    cli.add_argument("batches", choices=list(SIZES), nargs="+")
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    check(len(set(args.batches)) == len(args.batches), "Duplicate batch")
    os.environ["SOCIALEXEC_STREAM"] = "0"
    for batch in args.batches:
        if not launch(args.candidate, batch, args.live):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
