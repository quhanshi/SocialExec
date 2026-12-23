"""Freeze two independent CT jobs with an identical source and all 24 screen conditions."""
from pathlib import Path
import json
import hashlib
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


def validate(options):
    assert options.queue_dir == ROOT / "runs/parallel/socialtom_ct_effort_p18"
    jobs = parallel.plan_jobs(options)
    assert len(jobs) == 2
    prior = json.loads((ROOT/"runs/ct/ct_as01234_screen_p4/frozen_manifest.json").read_bytes())
    baseline = {t["record_key"]:t for t in prior["tasks"] if t["arm_alias"] in ("S0", "S4")}
    assert len(baseline) == 48
    for job, effort in zip(jobs, ("low", "none"), strict=True):
        m = job.frozen
        expected = ROOT / "runs/ct" / f"ct_s04_{effort}_screen_p18"
        assert job.benchmark == "ct" and job.directory.resolve() == expected
        assert m["effort"] == effort and len(m["tasks"]) == len(set(m["keys"])) == 48
        assert m["paired_units"] == 24 and set(m["keys"]) == set(baseline)
        assert m["docker_image_id"] and "deepseek" in m["model"].lower()
        assert m.get("transport_retry_stream_disconnect") and m.get("transport_streaming")
        assert all(hashlib.sha256((STAGE / k).read_bytes()).hexdigest() == v for k,v in m["hashes"].items())
        for field in ("upstream", "model", "budget", "protocol_version", "docker_image_id"):
            assert m[field] == prior[field], field
        fields = ("item_id","evaluated_seat","other_roles","env_seed","opening_sha256","repeat","pair_key","arm")
        for task in m["tasks"]:
            assert task["reasoning_effort"] == effort and not task["smoke_probe_bash"]
            assert all(task[k] == baseline[task["record_key"]][k] for k in fields)
    low, none = (job.frozen for job in jobs)
    for k in set(low) | set(none):
        if k not in ("effort", "tasks"):
            assert low[k] == none[k], k
    for a,b in zip(low["tasks"], none["tasks"], strict=True):
        assert {**a, "reasoning_effort":"none"} == b
    print("Verified 24 CT conditions x 2 methods x 2 effort settings", flush=True)


if __name__ == "__main__":
    options = parallel.parse_args()
    validate(options)
    result = parallel.run(options)
    if options.dry_run:
        assert all(p["ready"] for p in result["jobs"]), result["jobs"]
    print("queue", result["state"], flush=True)
    sys.exit(0 if result["state"] in ("completed", "dry_run") else 1)
