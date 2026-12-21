"""P43. Two fresh workspaces at each of two development states. Offline preflight by default."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

from reports.SocialExec_20261220.p41 import run as window
from reports.SocialExec_20261220.p42 import run as cap

HERE = Path(__file__).resolve().parent
ROOT, p, base = window.ROOT, window.p, window.base
read, check, sha = window.read, window.check, window.sha
OLD, NEW = window.NEW, "SocialExecV4.5"
ORDER = {"b32": (OLD, NEW), "d06": (NEW, OLD)}


def folder(name):
    check(name in ORDER, "unplanned case")
    return ROOT / "runs/prefix" / f"socialexec_branches_p43_{name}"


def reference(name):
    return cap.root(name) if name == "b32" else window.folder(name)


def plan(name):
    label = window.CASES[name]
    arms = ORDER[name]
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(folder(name)),
                         "--case", label, "--arms", *arms, "--model", base.MODEL, "--effort", base.EFFORT,
                         "--concurrency", "1", "--docker-concurrency", "1"])
    prefixes, units, manifest = p.plan(args)
    prefix = prefixes[label]
    ref_path = reference(name) / "frozen_manifest.json"
    ref = read(ref_path)
    check(sha(ref_path) == read(reference(name) / "verified.json")["manifest_sha256"], "unverified control")
    check(all(manifest[k] == ref[k] for k in ("model", "effort", "docker_image_id", "upstream"))
          and manifest["extra"]["cases"] == ref["extra"]["cases"], "development prefix or model drift")
    ws = manifest["shell_workspaces"]
    check(ws["socialexec_v44"] == ref["shell_workspaces"]["socialexec_v44"]
          and ws["socialexec_v45"]["compare_actions"] and not manifest.get("domain_tools"), "arm drift")
    limits = {k: ref["budget"][k] for k in ("max_private_steps_per_turn", "max_model_calls_per_turn",
                                             "max_tool_calls_per_turn", "max_tokens_per_call")}
    manifest["budget"].update(limits)
    check(manifest["budget"] == ref["budget"] and limits["max_tokens_per_call"] ==
          (16384 if name == "b32" else 6144), "budget")
    tasks = [replace(t, run_mode="p43_compare", budget_policy=replace(t.budget_policy, **limits)) for t in units]
    check(tuple(t.arm_alias for t in tasks) == arms and len({t.pair_key for t in tasks}) == 1
          and all(t.item_payload == prefix.payload() for t in tasks), "paired tasks")
    manifest.update(experiment_id=f"workspace/p43_{name}", benchmark=prefix.source["benchmark"],
                    protocol_version="screen_branches_p43", run_mode="p43_compare",
                    tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks])
    manifest["extra"].update(batch=name, steps=window.STEPS, order=arms, concurrency=1, docker_concurrency=1,
                             limits=dict(**base.LIMITS, max_requests=base.MAX_REQUESTS),
                             reference_sha256=sha(ref_path), scope="Two fresh arms, no preloaded scripts.")
    for src in (Path(__file__), HERE / "PLAN.md", Path(window.__file__), Path(base.__file__),
                Path(base.p34.__file__), Path(cap.__file__), *sorted((ROOT / "src/socialrsi/workspace").rglob("*.py"))):
        manifest["hashes"][src.relative_to(ROOT).as_posix()] = sha(src)
    return prefix, tasks, json.loads(json.dumps(manifest, default=str))


def probe(game, arm):
    """Synthetic numbers and actions for local transport checks only. Never in live prompts."""
    first = True
    ct_actions = [{"action": "propose", "offer": [1, n, 1, 0, 1]} for n in range(2)]
    actions = repr(ct_actions) if game == "ct" else "w.c['legal_moves'][:2]"
    reply = "propose" if game == "ct" else "PLAY"
    code = ("python -m w compare <<'PY'\nimport w\n"
            f"w.branches({actions}, lambda a: {{{reply!r}: (1, 0)}})\nPY")

    def fake(model, system, messages, **kwargs):
        nonlocal first
        calls = []
        if first and arm == NEW:
            calls.append(dict(name="bash", id="local", input=dict(command=code)))
        first = False
        if game == "ct":
            move = ct_actions[0]
        else:
            prompt = messages[0]["content"]
            legal = json.loads(prompt.partition("LEGAL MOVES (pick exact JSON object matching one entry):\n")[2].splitlines()[0])
            move = legal[0]
        return dict(text="" if calls else json.dumps(move), tool_calls=calls,
                    finish_reason="tool_calls" if calls else "stop", usage=dict(input_tokens=1, output_tokens=1))
    return fake


def preview(root, prefix, tasks, manifest):
    expected, openings = None, {}
    for t in tasks:
        row, turns = window.play(t, prefix, manifest, probe(t.benchmark, t.arm_alias))
        check(not row["parse_failed"] and not any(x["repair_attempted"] for x in turns), "preflight action")
        for i, turn in enumerate(turns):
            audit = turn["audit"]
            if t.arm_alias == NEW:
                e, = audit["bash_audit"]
                check(bool(e.get("scheduled_check")) == bool(i) and e["result_delivered"]
                      and e.get("comparison_committed") == 0 and audit["action_comparison"]["selected"] == 0
                      and e["comparison"]["varies_by_action"] is False, "preflight comparison")
                if i:
                    check(audit["comparison_feedback"]["turn"] == turns[i-1]["turn_idx"], "missing revealed response")
            else:
                check("action_comparison" not in audit and not audit.get("bash_audit"), "control contamination")
        observed = [(x["visible_sha256"], x["outcome"]) for x in turns]
        if expected is None:
            expected = observed
        check(observed == expected, "environment divergence in preflight")
        openings[t.record_key] = turns[0]["first"]
    name = manifest["extra"]["batch"]
    ref = reference(name)
    previous = read(ref / "frozen_manifest.json")
    old_key, = [t["record_key"] for t in previous["tasks"] if t["arm_alias"] == OLD]
    control, = [t.record_key for t in tasks if t.arm_alias == OLD]
    check(p._digest(openings[control]) == previous["extra"]["opening_hashes"][old_key], "V4.4 prompt changed")
    check(len({x["user"] for x in openings.values()}) == 1, "different native history")
    manifest["extra"]["opening_hashes"] = {k: p._digest(v) for k, v in openings.items()}
    p.save_snapshot(root / "openings.json", openings)
    p.save_snapshot(root / "preview_manifest.json", manifest)
    print(name, "matched openings, independent workspaces,", len(expected), "local decisions per arm")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=ORDER, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    root = folder(args.case)
    if (root / "frozen_manifest.json").exists():
        print("Frozen. No additional requests.")
        return
    if args.live:
        check((root / "preview_manifest.json").is_file(), "run local preflight first")
        return window.live(root, *plan(args.case))
    preview(root, *plan(args.case))


if __name__ == "__main__":
    raise SystemExit(main())
