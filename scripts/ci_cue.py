"""Complete CI interactions with the same reminder as the frozen follow-up study."""
import argparse
from dataclasses import asdict, dataclass
from random import Random

from ci_information import InfoTask, ci
from ci_notes_transfer import HINT_LINE

RUNS = ci.ROOT / "runs" / "ci_cue"
STAGES = {"distributed": (0, 1, 2), "early": (0,)}


@dataclass(frozen=True)
class CueTask(InfoTask):
    chat_reminder: str = HINT_LINE

    @property
    def record_key(self):
        return super().record_key + "::cue"


def plan(stage):
    originals = ci.plan(stage="all", environment="chat", dimensions=["sharing_and_seeking_information"],
                        arms=["skill", "notes"], seeds=STAGES[stage])
    groups = {}
    for t in originals:
        groups.setdefault((t.scenario, t.seed), []).append(CueTask(**asdict(t), condition=stage))
    assert len(groups) == 19 * len(STAGES[stage])
    blocks = list(groups.values())
    rng = Random(1715)
    rng.shuffle(blocks)
    for group in blocks:
        assert {t.arm for t in group} == {"skill", "notes"} and len(group) == 2
        rng.shuffle(group)
    return [t for group in blocks for t in group]


def preview(tasks):
    from dataclasses import replace
    from socialrsi.adapters.benchmarks.ci.dual_workspace import interface_note
    clean = {}
    def capture(t, system, messages, opening):
        key = t.scenario, t.seed
        prefix = system.rstrip()
        if t.chat_reminder:
            assert prefix.endswith("\n\n" + HINT_LINE) and prefix.count(HINT_LINE) == 1
            prefix = prefix.removesuffix("\n\n" + HINT_LINE)
        assert HINT_LINE not in prefix and all(HINT_LINE not in m["content"] for m in messages)
        if t.arm == "notes":
            suffix = "\n\n" + interface_note("chat_notes")
            assert prefix.endswith(suffix)
            prefix = prefix.removesuffix(suffix)
        clean.setdefault(key,set()).add((prefix, ci.opening_digest(messages), opening))
    result = ci.check_openings_offline(tasks + [replace(t, chat_reminder="") for t in tasks], on_decision=capture)
    assert not result["api_calls"] and len(clean)*2 == len(tasks) and all(len(s)==1 for s in clean.values())
    print(result, "verified", len(clean), "paired openings with and without the reminder")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("preview", "run"))
    p.add_argument("--stage", choices=tuple(STAGES), default="distributed")
    p.add_argument("--max-balance-drop", type=float)
    args = p.parse_args()
    tasks = plan(args.stage)
    if args.action == "preview":
        preview(tasks)
    else:
        if not args.max_balance_drop or not 0 < args.max_balance_drop < float("inf"):
            p.error("Specify a positive balance drawdown threshold in USD")
        result = ci.execute(tasks, run_id=f"ci_cue_{args.stage}_1214_v1", runs_root=RUNS, fixed_openings=True,
                            max_balance_drop=args.max_balance_drop, max_tokens=60000*len(tasks),
                            concurrency=16, max_concurrency=24)
        print(result["state"], result["pending"])
