"""Four-arm RHS windows. Run with python -m reports.SocialExec_20261220.p24.run."""
import argparse
import json
from pathlib import Path

from reports.SocialExec_20261220.p22 import run as window
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file

ARMS = ("A", "DomainTools", "SocialExec", "SocialExec+Domain")
RUN = ROOT / "runs/prefix/socialexec_controls_p24"
PREVIOUS = ROOT / "runs/prefix/socialexec_controls_p23"
PLAN = Path(__file__).resolve().parents[1] / "p23/PLAN.md"
LIMITS = {"max_balance_drop": "0.35", "max_tokens": 250000}


def plan():
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(RUN),
                         "--case", window.CASES[0], "--case", window.CASES[1], "--arms", *ARMS,
                         "--model", "deepseek-v4.1-flash-1214", "--effort", "low", "--concurrency", "2"])
    prefixes, tasks, m = p.plan(args)
    tasks = [window.Window(**{**vars(t), "run_mode": "window_diagnostic"}) for t in tasks]
    m.update(experiment_id="workspace/rhs_window", protocol_version="screen_rhs_window_v1",
             benchmark="rhs", run_mode="window_diagnostic", tasks=[t.manifest_entry() for t in tasks],
             keys=[t.record_key for t in tasks])
    m["extra"].update(scope="Three consecutive decisions with native feedback",
                      steps=window.STEPS, limits=LIMITS)
    for src in (Path(__file__).resolve(), Path(window.__file__).resolve(), PLAN):
        m["hashes"][src.relative_to(ROOT).as_posix()] = sha256_file(src)
    previous = json.loads((PREVIOUS / "frozen_manifest.json").read_bytes())
    old = json.loads((window.RUN / "frozen_manifest.json").read_bytes())
    if (not m["docker_image_id"] or m["extra"]["cases"] != old["extra"]["cases"]
            or any(m[k] != previous[k] for k in ("budget", "model", "effort", "docker_image_id", "shell_workspaces"))
            or previous["domain_tools"]["tools"]["rhs"] != m["domain_tools"]["tools"]["rhs"]
            or any(m["hashes"][k] != previous["hashes"][k] for k in m["hashes"].keys() & previous["hashes"].keys())
            or len(tasks) != 8 or len(set(m["keys"])) != 8 or window.STEPS != 3):
        raise ValueError("Window inputs, engine, workspace or pairing changed")
    return prefixes, tasks, m


def preview(prefixes, tasks, manifest):
    def fake(*args, **kwargs):
        return dict(text='{"action":0}', usage={"input_tokens": 1, "output_tokens": 1})
    rows = [window.sample(t, prefixes[t.item_payload["case"]], fake, manifest["docker_image_id"], None,
                          save=False) for t in tasks]
    for pair in {r["pair_key"] for r in rows}:
        cases = [r for r in rows if r["pair_key"] == pair]
        if (set(r["arm_alias"] for r in cases) != set(ARMS) or any(r["parse_failed"] for r in cases)
                or len({r["window_payoff"] for r in cases}) != 1):
            raise ValueError("Native replay mismatch")
    if (RUN / "frozen_manifest.json").exists():
        raise ValueError("A frozen run already exists")
    p.save_snapshot(RUN / "preview_manifest.json", manifest)
    print("8 windows, 24 scripted decisions, 0 API calls. Same P22 openings and P23 controls.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    prefixes, tasks, manifest = plan()
    if not args.live:
        return preview(prefixes, tasks, manifest)
    progress = json.loads((PREVIOUS / "progress.json").read_bytes())
    if progress["state"] != "completed" or progress["stop_reason"] or progress["errors"]:
        raise ValueError("P23 must finish without a stop or failure before P24")
    if json.loads((RUN / "preview_manifest.json").read_bytes()) != json.loads(json.dumps(manifest, default=str)):
        raise ValueError("Preflight changed")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    profile, = profiles
    # P22 keeps the destination in its module. Bind it once for this isolated CLI
    # before creating any threads. The P22 driver and its frozen data stay intact.
    window.RUN = RUN

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            return window.sample(task, prefixes[task.item_payload["case"]], model, manifest["docker_image_id"],
                                 scheduler.docker_semaphore, save=True)

    result = p.execute_batch(tasks=tasks, run_dir=RUN, frozen=manifest, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=2,
                             max_concurrency=2, docker_concurrency=1, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: result[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(result["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
