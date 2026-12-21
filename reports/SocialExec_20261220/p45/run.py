"""P45 uses two fresh sets of single decisions, with identical calls except for the stress receipt."""
from dataclasses import replace

from reports.SocialExec_20261220.p44 import run as original
from reports.SocialExec_20261220.p44.replay import ROOT, check, p, read, window
from .replay import HERE

RUN = ROOT / "runs/prefix/socialexec_stress_p45_d06"
ARMS = ("History", "Stress")


def receipts():
    old = read(original.HERE / "replay.json")["hanabi"]
    new = read(HERE / "replay.json")["hanabi"]
    check(all(new[k] == old[k] for k in ("source_sha256", "original", "prior_counts")), "different program")
    # Pin the complete delta, including which actions have no past responses.
    delta = ("\nSensitivity only. If the prior reply mix for each action type recurs, mean changes:"
             "\nREVEAL_RANK(0) 0.4555 -> -0.8\nREVEAL_RANK(4) 0.029 -> -0.8"
             "\nREVEAL_RANK(2) -0.016 -> -0.8\nNo matching history for other action types.")
    check(new["with_history"] == old["with_history"] + delta, "unexpected sensitivity text")
    return old["with_history"], new["with_history"]


def plan():
    prefix, _, prior_tasks, m, previous = original.plan()
    archive = original.RUN / "frozen_manifest.json"
    prior = read(archive)
    check(all(m[k] == prior[k] for k in ("upstream", "model", "effort", "budget", "extra", "tasks", "split"))
          and previous == read(original.HERE / "inputs.json"), "P44 not reproduced")
    tables = dict(zip(ARMS, receipts(), strict=True))
    rename = dict(zip(original.ARMS, ARMS, strict=True))
    tasks = [replace(t, arm=rename[t.arm], arm_alias=rename[t.arm], run_mode="p45_fixed") for t in prior_tasks]
    check(len({t.record_key for t in tasks}) == original.REQUESTS and
          len({t.pair_key for t in tasks}) == original.REPEATS, "pair balance")
    inputs = {}
    for arm in ARMS:
        system, msgs = original.Display(tables[arm]).render_turn_prompt(prefix.visible, tasks[0].evaluated_seat)
        inputs[arm] = dict(system=system, user=msgs[0]["content"])
    a, b = (inputs[arm] for arm in ARMS)
    check(a == previous["TableHistory"] and a["system"] == b["system"]
          and b["user"] == a["user"] + tables["Stress"][len(tables["History"]):], "prompt drift")
    m.update(experiment_id="workspace/p45_stress", protocol_version="fixed_stress_p45", run_mode="p45_fixed",
             arms=list(ARMS), tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks],
             method_notes=dict(History="P44 table and history", Stress="Plus historical response stress calculation"))
    m["extra"].update(prompt_hashes={k: p._digest(v) for k, v in inputs.items()},
                      p44_manifest_sha256=window.sha(archive),
                      scope="Exploratory display diagnostic on one previously inspected state. Two fresh arms.")
    for f in (HERE / "PLAN.md", HERE / "run.py", HERE / "replay.py", HERE / "replay.json",
              original.HERE / "inputs.json", ROOT / "src/socialrsi/workspace/shell.py"):
        m["hashes"][f.relative_to(ROOT).as_posix()] = window.sha(f)
    return prefix, tables, tasks, m, inputs


if __name__ == "__main__":
    raise SystemExit(original.launch(plan, RUN, HERE))
