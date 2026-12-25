"""Development tasks only. The handoff policy never receives partner or deck identifiers."""
from dataclasses import replace
from types import SimpleNamespace

from socialrsi.experiments.social_tom_prefix import BENCHMARKS
from socialrsi.experiments.socialexec_study import design
from socialrsi.experiments.socialexec_loop.plan import PANEL,require


def groups(fresh=False):
    pilot = {f"D{i:02}" for i in PANEL["hanabi"]}
    jobs = [j for j in design.games("screen") if j.data.benchmark=="hanabi" and j.arm=="Program"]
    parts = {"previous":[], "other_seats":[], "other_decks":[], "stress":[]}
    for j in jobs:
        parts["previous" if j.scenario in pilot else "other_seats"].append(j)
    partners = ["iggi","conservative_safe","flawed","hle_simple"]
    args = SimpleNamespace(split="offline_dev",arms=["A"],model=design.MODEL,effort=design.EFFORT,
                           repeats=[0],partners=partners)
    selected = BENCHMARKS["hanabi"].plan(args,run_mode="offline_validation")
    for i,t in enumerate(sorted(selected,key=lambda t:t.pair_key),1):
        group = "other_decks" if t.other_roles in partners[:2] else "stress"
        case = f"V{i:02d}"
        task = replace(t,arm="Program",arm_alias="Program",initial_workspace=jobs[0].data.initial_workspace)
        parts[group].append(design.Job(case+"/Program","Program",case,
                                       {"base_unit":t.item_id,"seat":t.evaluated_seat,"partner":t.other_roles},task))
    require([len(v) for v in parts.values()]==[12,12,16,16], "panel size")
    require(len({j.data.pair_key for g in parts.values() for j in g})==56, "paired identities")
    require(not {j.data.item_id for j in jobs}.intersection(t.item_id for t in selected), "deck overlap")
    if fresh:
        # The native offline planner uses deck_seed + 1000 * repeat as the actual HLE seed.
        # These two disjoint repeat indices stay outside the standard split's 70k..90k range.
        args.repeats = [40,41]
        extra = BENCHMARKS["hanabi"].plan(args,run_mode="offline_validation")
        require(len(extra)==64 and len({t.env_seed for t in extra})==8 and
                all(t.split=="offline_dev" and t.env_seed>90000 for t in extra), "fresh repeats")
        parts["fresh_regular"],parts["fresh_stress"] = [],[]
        for i,t in enumerate(sorted(extra,key=lambda t:t.pair_key),1):
            group = "fresh_regular" if t.other_roles in partners[:2] else "fresh_stress"
            case = f"F{i:02d}"
            task = replace(t,arm="Program",arm_alias="Program",initial_workspace=jobs[0].data.initial_workspace)
            parts[group].append(design.Job(case+"/Program","Program",case,
                                           {"base_unit":t.item_id,"seat":t.evaluated_seat,"partner":t.other_roles},task))
        require(len({j.data.pair_key for g in parts.values() for j in g})==120,"repeat collision")
    return parts
