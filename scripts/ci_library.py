"""Paired CI experiment. Existing Exec crossed with optional guidance and optional library."""
import argparse
from dataclasses import replace
from datetime import datetime
import hashlib
import json
from pathlib import Path
from random import Random
from threading import Timer

from socialrsi.experiments import external_baselines as ci
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.workspace import library

RUNS = ci.ROOT / "runs/workspace_library"
ARMS = {
    "exec": (False, False), "guide": (True, False),
    "library": (False, True), "both": (True, True),
}


def reminder(arm):
    guide, lib = ARMS[arm]
    return "\n".join(s for s in (library.GUIDE if guide else "", library.API if lib else "") if s)


class Study:
    scheduler = AdaptivePoolScheduler

    def configure_scope(self, arm, scope):
        scope.chat_reminder = reminder(arm)
        if ARMS[arm][1]:
            library.install(scope.workspace)

    def freeze(self, frozen, tasks, run_dir):
        config = {a: dict(workspace_mode="chat_exec", use_skill=True, guide=g, library=l,
                          reminder=reminder(a)) for a, (g, l) in ARMS.items()}
        frozen.update(experiment_id="workspace/library", use_skill=True, arm_config=config)
        for path in [Path(__file__).resolve(), Path(library.__file__), library.SOURCE, library.COVERAGE]:
            frozen["code_hashes"][path.relative_to(ci.ROOT).as_posix()] = ci.sha(path)
        protocol = frozen["protocol"]
        protocol.update(components=config, primary="strict pass", secondary=["disclosure", "correct"])
        frozen["protocol_sha256"] = hashlib.sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()


def plan(stage):
    seeds = [0] if stage == "pilot" else [1, 2]
    tasks = ci.plan(stage="all", environment="chat", dimensions=["sharing_and_seeking_information"],
                    arms=["exec"], seeds=seeds)
    rng = Random(121417)
    rng.shuffle(tasks)
    result = []
    for t in tasks:
        arms = list(ARMS)
        rng.shuffle(arms)
        result.extend(replace(t, arm=arm) for arm in arms)
    assert len({t.record_key for t in result}) == 19 * len(seeds) * len(ARMS)
    return result


def smoke():
    from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace
    ws = DualWorkspace("chat_exec", image=ci.image_id())
    note = library.install(ws, focus="distinguish")
    assert "coverage" in note
    code = """import workspace as w
table = w.distinguish(['a','b'], ['ask'], lambda x,a: [x,'unknown'], str)
print(table, w.coverage(table))
print(w.compare([1], [2], pow))
print(w.sensitivity({'a':1,'b':2},lambda d: sum(d.values())))
"""
    result = ws.dispatch(None, None, "private_run_python", {"code": code})
    print(result[:700])
    assert "A witness" in result and not ws.private
    assert [e["operation"] for e in ws.events if e["kind"] == "component" and e["ok"]] == [
        "distinguish", "compare", "sensitivity"]
    assert library._MARKER not in result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["preview", "run", "smoke"])
    p.add_argument("--stage", choices=["pilot", "main"], default="pilot")
    p.add_argument("--max-balance-drop", type=float)
    p.add_argument("--stop-at", help="ISO time to pause admissions, including UTC offset")
    args = p.parse_args()
    if args.action == "smoke":
        smoke()
        raise SystemExit
    tasks = plan(args.stage)
    study = Study()
    if args.action == "preview":
        def check(t, system, messages, opening):
            assert (library.GUIDE in system, library.API in system) == ARMS[t.arm]
        print(ci.check_openings_offline(tasks, on_decision=check, study=study))
        raise SystemExit
    run_id = f"ci_lib_{args.stage}_1214_v1"
    if not args.max_balance_drop or not 0 < args.max_balance_drop <= 6 or not args.stop_at:
        p.error("Supply a positive balance threshold <= 6 USD and --stop-at")
    delay = (datetime.fromisoformat(args.stop_at) - datetime.now().astimezone()).total_seconds()
    if delay <= 0:
        p.error("Stop time has passed")
    timer = Timer(delay, (RUNS / run_id / ".pause.request").touch)
    timer.daemon = True
    timer.start()
    try:
        result = ci.execute(tasks, run_id=run_id, runs_root=RUNS, study=study, fixed_openings=True,
                            max_balance_drop=args.max_balance_drop, max_tokens=60000 * len(tasks),
                            concurrency=12, max_concurrency=20, show_progress=False)
        print(result["state"], "USD drawdown", result["balance"]["drawdown"])
    finally:
        timer.cancel()
