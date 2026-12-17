"""Close the directed cue study. Cross Skill and Notes on 19 CI scenarios x 2 seeds."""
import argparse
from dataclasses import asdict, replace
from random import Random
from ci_cue import CueTask, RUNS, HINT_LINE, ci
from socialrsi.adapters.benchmarks.ci.dual_workspace import interface_note

RUN_ID = "ci_cue_close152_v2"


def plan():
    starts = ci.plan(stage="all", environment="chat", dimensions=["sharing_and_seeking_information"],
                     arms=["base"], seeds=[0, 1])
    rng = Random(1732)
    rng.shuffle(starts)
    tasks = []
    for start in starts:
        t = CueTask(**asdict(start))
        block = [replace(t, arm=a, use_skill=a in ("notes", "skill"))
                 for a in ("base", "skill", "notes_no_skill", "notes")]
        rng.shuffle(block)
        tasks.extend(block)
    assert len({t.record_key for t in tasks}) == len(tasks) == 152
    return tasks


def preview(tasks):
    common = {}
    skill = ci.load_universal_skill(ci.ROOT)[0].strip()

    def capture(t, system, messages, opening):
        prompt = system.rstrip()
        for suffix in (HINT_LINE, interface_note("chat_notes") if t.arm.startswith("notes") else "",
                       skill if t.use_skill else ""):
            if suffix:
                assert prompt.endswith(suffix), t.arm
                prompt = prompt.removesuffix(suffix).rstrip()
        assert HINT_LINE not in prompt and skill not in prompt
        common.setdefault((t.scenario, t.seed), set()).add((prompt, ci.opening_digest(messages), opening))

    info = ci.check_openings_offline(tasks, on_decision=capture)
    assert info["verified_branches"] == len(tasks) and len(common) == 38 and all(len(g) == 1 for g in common.values())
    print(info, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-balance-drop", type=float)
    cap = p.parse_args().max_balance_drop
    tasks = plan()
    if cap is None:
        # Preflight imports CI before routes are configured. Run it in a separate process.
        preview(tasks)
    else:
        if not 0 < cap <= 2.35:
            p.error("Use a positive threshold up to USD 2.35")
        result = ci.execute(tasks, run_id=RUN_ID, runs_root=RUNS, fixed_openings=True,
                            max_balance_drop=cap, max_tokens=9200000, concurrency=32, max_concurrency=50)
        print(result["state"], result["pending"])
