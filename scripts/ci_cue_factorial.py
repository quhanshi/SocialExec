"""Concurrent randomized CI replication using the same reminders as the HiddenBench holdout."""
import argparse
from dataclasses import asdict, dataclass
from pathlib import Path
from random import Random

from ci_cue import CueTask, RUNS, ci
from hb_cue import PROMPTS


@dataclass(frozen=True)
class Condition(CueTask):
    variant: str = ""
    driver_hash: str = ""

    @property
    def record_key(self):
        return super().record_key + "::" + self.variant


def plan():
    driver = ci.sha(Path(__file__))
    groups = {}
    for task in ci.plan(stage="all",environment="chat",dimensions=["sharing_and_seeking_information"],
                        arms=["skill","notes"],seeds=[0,1,2]):
        for variant,line in PROMPTS.items():
            t=Condition(**asdict(task),variant=variant,chat_reminder=line,driver_hash=driver)
            groups.setdefault((t.scenario,t.seed),[]).append(t)
    rng=Random(1718)
    blocks=list(groups.values())
    rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    tasks=[t for block in blocks for t in block]
    assert len(tasks)==len({t.record_key for t in tasks})==342
    return tasks


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-balance-drop",type=float)
    args=parser.parse_args()
    tasks=plan()
    if args.max_balance_drop is None:
        from socialrsi.adapters.benchmarks.ci.dual_workspace import interface_note
        canonical={}
        def capture(t,system,messages,opening):
            system=system.rstrip()
            for suffix in (t.chat_reminder,interface_note("chat_notes") if t.arm=="notes" else ""):
                if suffix:
                    assert system.endswith("\n\n"+suffix)
                    system=system.removesuffix("\n\n"+suffix)
            canonical.setdefault((t.scenario,t.seed),set()).add((system,ci.opening_digest(messages),opening))
        print(ci.check_openings_offline(tasks,on_decision=capture))
        assert len(canonical)==57 and all(len(s)==1 for s in canonical.values())
    else:
        if not 0<args.max_balance_drop<float("inf"):
            parser.error("Specify a positive balance threshold in USD")
        result=ci.execute(tasks,run_id="ci_cue_factorial342_v1",runs_root=RUNS,fixed_openings=True,
                          max_balance_drop=args.max_balance_drop,max_tokens=21500000,
                          concurrency=32,max_concurrency=56)
        print(result["state"],result["pending"])
