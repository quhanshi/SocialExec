"""Fixed CI chat openings crossed with early publication of the scripted seat's record."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from functools import lru_cache
from random import Random

from socialrsi.experiments import external_baselines as ci

ARMS = ("base", "skill", "notes", "exec")
PILOT = {("n_palindrome_bound", 0), ("r_emergency_evacuation_center_choice", 0)}
RUNS = ci.ROOT / "runs" / "ci_information"


@lru_cache(None)
def public_record(path):
    episode, record = ci.load_source(ci.ROOT, path)
    seat = episode["scripted_teammate"]["seat"]
    facts = record["private_facts"][seat]
    if not facts or not all(isinstance(f, str) and f.strip() for f in facts):
        raise ValueError(f"Missing facts in {path}")
    return "\n".join("- " + fact for fact in facts)


@dataclass(frozen=True)
class InfoTask(ci.ExternalBaselineTask):
    condition: str = "distributed"

    @property
    def announcement(self):
        return public_record(self.path) if self.condition == "early" else ""

    @property
    def record_key(self):
        return f"{super().record_key}::{self.condition}"


def plan(stage):
    originals = ci.plan(stage="all", environment="chat", dimensions=["sharing_and_seeking_information"],
                        arms=ARMS, seeds=[0, 1, 2])
    groups = defaultdict(list)
    for t in originals:
        key = t.scenario, t.seed
        if stage != "all" and (key in PILOT) != (stage == "pilot"):
            continue
        for condition in ("distributed", "early"):
            groups[key].append(InfoTask(**asdict(t), condition=condition))
    rng = Random(1710)
    blocks = list(groups.values())
    rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    tasks = [t for block in blocks for t in block]
    expected = dict(pilot=16, main=440, all=456)[stage]
    if len(tasks) != expected or len({t.record_key for t in tasks}) != expected:
        raise ValueError("Unexpected paired CI design")
    return tasks


def preview(tasks):
    matched = defaultdict(set)

    def check(t, system, messages, opening):
        msg, = messages
        event = "[Round 1] Shared record: " + public_record(t.path) + "\n\n"
        content = msg["content"]
        if content.count(event) != int(t.condition == "early"):
            raise ValueError(t.record_key)
        # On 18 empty prefixes the first event replaces CI's no-message placeholder.
        stripped = content.replace(event, "").replace("Team channel so far:\n\n(no messages yet)\n\n",
                                                       "Team channel so far:\n\n", 1)
        matched[t.scenario, t.seed, t.arm].add((system, stripped, opening))

    result = ci.check_openings_offline(tasks, on_decision=check)
    if len(matched) * 2 != len(tasks) or any(len(values) != 1 for values in matched.values()):
        raise ValueError("First requests differ outside the public record")
    print(result, Counter((t.condition, t.arm) for t in tasks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "run"])
    parser.add_argument("--stage", choices=["all", "pilot", "main"], default="all")
    parser.add_argument("--max-balance-drop", type=float)
    args = parser.parse_args()
    tasks = plan(args.stage)
    if args.action == "preview":
        preview(tasks)
    else:
        if args.stage == "all" or not args.max_balance_drop or not 0 < args.max_balance_drop < float("inf"):
            parser.error("Specify --stage pilot or main and a positive --max-balance-drop in USD")
        pilot = args.stage == "pilot"
        result = ci.execute(tasks, run_id=f"ci_info_{args.stage}_1214_v1", runs_root=RUNS,
                            fixed_openings=True, max_balance_drop=args.max_balance_drop,
                            max_tokens=900000 if pilot else 18000000,
                            concurrency=12 if pilot else 24, max_concurrency=16 if pilot else 40)
        print(result)
