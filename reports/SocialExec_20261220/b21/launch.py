"""Hold the native environment seed fixed on b21. Resample the evaluated seat."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STAGE = ROOT / "runs/overnight/socialexec_20261220/ct_effort_live"
assert __debug__ and Path.cwd().resolve() == ROOT
sys.path.insert(0, str(STAGE / "src"))
from socialrsi import env
env.DEFAULT_WORKSPACE_ROOT = ROOT
from socialrsi.experiments import ct, parallel, social_tom_suite
assert ct.ROOT == social_tom_suite.ROOT == STAGE
parallel.ROOT = ROOT
native_plan, native_manifest = ct.plan, ct.build_manifest


def plan(args, **kwargs):
    tasks = native_plan(args, **kwargs)
    assert len(tasks) == 60 and all(t.item_id == "ct_b21" and t.evaluated_seat == "P0"
                                    and t.env_seed == 21 + 1000 * t.repeat for t in tasks)
    return [replace(t, env_seed=21) for t in tasks]


def manifest(episodes):
    m = native_manifest(episodes)
    if not episodes:
        return m
    p18 = json.loads((ROOT/"runs/ct/ct_s04_low_screen_p18/frozen_manifest.json").read_bytes())
    p4 = json.loads((ROOT/"runs/ct/ct_as01234_screen_p4/frozen_manifest.json").read_bytes())
    for k in ("model", "budget", "hashes", "upstream", "effort", "docker_image_id", "shell_workspaces"):
        assert json.loads(json.dumps(m[k], default=str)) == p18[k], k
    assert m["docker_image_id"] and m["effort"] == "low"
    assert all(hashlib.sha256((STAGE/k).read_bytes()).hexdigest() == v for k,v in m["hashes"].items())
    ref = {(r["arm_alias"], r["other_roles"]):r for r in p4["tasks"]
           if r["item_id"]=="ct_b21" and r["evaluated_seat"]=="P0"}
    assert {(r["arm_alias"], r["other_roles"], r["repeat"]) for r in m["tasks"]} == {
        (arm, opp, repeat) for arm in ("A", "S0", "S4") for opp in ("ToM0", "ToM1")
        for repeat in range(10)}
    for r in m["tasks"]:
        expected = ref[r["arm_alias"], r["other_roles"]]
        assert all(r[k] == expected[k] for k in ("opening_sha256", "arm", "smoke_probe_bash",
                   "env_seed", "reasoning_effort", "protocol_version", "model"))
    assert len(set(m["keys"])) == 60 and m["paired_units"] == 20
    m["extra"] = {**(m.get("extra") or {}), "fixed_environment_seed": 21,
                  "protocol_sources": {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                                       for f in (HERE/"PLAN.md", Path(__file__))}}
    print("B21 frozen P18 inputs and seed verified, 60 games", flush=True)
    return m


if __name__ == "__main__":
    ct.plan, ct.build_manifest = plan, manifest
    options = parallel.parse_args()
    assert options.queue_dir == ROOT/"runs/parallel/socialtom_b21_p20"
    job, = parallel.plan_jobs(options)
    assert job.benchmark == "ct" and job.directory.resolve() == ROOT/"runs/ct/ct_b21_low_screen_p20"
    result = parallel.run(options)
    if options.dry_run:
        assert all(p["ready"] for p in result["jobs"]), result["jobs"]
    print("queue", result["state"], flush=True)
    sys.exit(0 if result["state"] in ("completed", "dry_run") else 1)
