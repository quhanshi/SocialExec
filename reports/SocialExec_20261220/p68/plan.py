"""P68 reuses the 60 P67 text conditions. Selection never reads a score."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import json
from pathlib import Path

from reports.SocialExec_20261220.p67 import design as p67
from socialrsi.agents.social_tom import resolve_method_id
from socialrsi.agents.social_tom.methods import method_alias
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.controller import frozen_with_transport

HERE = Path(__file__).resolve().parent
P67 = HERE.parent / "p67"
EXPORT = "cc9cfe338e6fcee2e1b64e463d36c961bef1b49c8e554b425194dec38ba84a5f"
SPECIAL = {"ct": "KR", "rhs": "Structured", "hanabi": "Sherlock"}
COMMON = ("CodeAct", "CodeActMemory", "T", "H")
FIRST = {"ct": 5, "rhs": 1, "hanabi": 3}
PILOT = 75
TOTAL = 300
EXPERIMENT = "socialexec/p68_baselines_v1"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inputs():
    check(sha256_file(P67 / "export.json") == EXPORT, "Changed P67 export manifest")
    files = p67.read(P67 / "export.json")["files"]
    for name in ("design.json", "coverage.csv", "episodes.jsonl", "local_lock.json", "holdout.json"):
        check(sha256_file(P67 / name) == files[name], "Changed P67 input: " + name)
    return files


def schedule(*, offline=False):
    inputs()
    registered = [r for r in p67.read(P67 / "design.json")["local_rows"] if r["wave"]]
    coverage = p67.table(P67 / "coverage.csv")
    pairs = {r["task"]["pair_key"] for r in registered}
    check(len(registered) == len(coverage) == len(pairs) == 60
          and pairs == {r["pair"] for r in coverage if r["status"] == "valid"},
          "Expected exactly the 60 scored P67 conditions")
    originals = {t.pair_key: t for g in SPECIAL for t in p67.pool(g) if t.pair_key in pairs}
    check(set(originals) == pairs, "P67 conditions no longer match the native planners")
    phases = {True: [], False: []}
    for r in registered:
        base = originals[r["task"]["pair_key"]]
        check(base.manifest_entry() == r["task"], "Changed opening or metadata: " + base.pair_key)
        check(base.model == p67.MODEL and base.effort == "low" and base.budget_policy.max_tokens_per_call == 32768
              and base.budget_policy.max_model_calls_per_turn == 5
              and base.budget_policy.max_total_tokens_per_turn is None, "Changed P67 model or turn budget")
        phases[r["index"] < FIRST[base.benchmark]].append(base)

    # Start the long games early. Rotate method order within each game, independent of scores.
    result = []
    for pilot, group in phases.items():
        expected = {"ct": 10, "rhs": 2, "hanabi": 3} if pilot else {"ct": 30, "rhs": 8, "hanabi": 7}
        check(Counter(t.benchmark for t in group) == expected, "Unexpected panel sizes")
        rank = {"hanabi": 0, "rhs": 1, "ct": 2}
        group.sort(key=lambda t: rank[t.benchmark])
        positions = Counter()
        for t in group:
            g = t.benchmark
            names = COMMON + (SPECIAL[g],)
            shift = positions[g] % len(names)
            positions[g] += 1
            for name in names[shift:] + names[:shift]:
                method = resolve_method_id(name, benchmark=g)
                result.append(replace(t, arm=method, arm_alias=method_alias(method),
                                      run_mode="offline_scripted" if offline else t.run_mode))
    check(len(result) == len({t.record_key for t in result}) == TOTAL, "Duplicate or missing episode")
    return result


def manifest(tasks):
    """Always freeze the full experiment, even when dispatching just the pilot."""
    native = {}
    for game, module in p67.MODULES.items():
        deps = module.check_deps()
        check(deps["ready"], f"{game} dependencies unavailable: {deps.get('error', deps)}")
        native[game] = module.build_manifest([t for t in tasks if t.benchmark == game])
    images = p67.read(P67 / "local_lock.json")["images"]
    base = native["ct"]
    check(all(m["docker_image_id"] == images["guest"] and m["budget"] == base["budget"]
              for m in native.values()), "Verify the P67 socialexec-ci:py312 image and model limits")
    check(native["hanabi"]["upstream"]["hle_docker_image_id"] == images["environment"],
          "Verify the P67 socialexec-hle:54e7959 image")
    hashes = {k: h for m in native.values() for k, h in m["hashes"].items()}
    for path in (HERE / "plan.py", HERE / "run.py", P67 / "design.py"):
        hashes[path.relative_to(ROOT).as_posix()] = sha256_file(path)
    obj = dict(experiment_id=EXPERIMENT, benchmark="socialexec_p68", protocol_version="p68_v1",
               model=base["model"], effort=base["effort"], budget=base["budget"], split=base["split"],
               run_mode=base["run_mode"], docker_image=base["docker_image"], docker_image_id=images["guest"],
               upstream={g: m["upstream"] for g, m in native.items()},
               arms=list(dict.fromkeys(t.arm for t in tasks)),
               method_notes={k: v for m in native.values() for k, v in m["method_notes"].items()},
               tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks],
               episodes=len(tasks), paired_units=len({t.pair_key for t in tasks}), hashes=hashes,
               extra=dict(p67_export=EXPORT, pilot_keys=[t.record_key for t in tasks[:PILOT]],
                          native={g: {k: m[k] for k in ("protocol_version", "arms", "h_prediction_schema", "extra")}
                                  for g, m in native.items()}))
    return json.loads(json.dumps(frozen_with_transport(obj), default=str))
