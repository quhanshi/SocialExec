"""The 24 previously used development seeds, with both roles for each. No held-out data."""
from contextlib import contextmanager
from dataclasses import replace

from socialrsi.adapters.benchmarks.rhs.adapter import RepeatedHideSeekAdapter
from socialrsi.adapters.benchmarks.rhs.splits import DEFAULT_SPLITS_PATH, RHSSeedSpec
from socialrsi.experiments.social_tom_suite import SOCIAL_TOM_BUDGET_POLICY, SocialTomEpisode
from socialrsi.experiments.socialexec_loop.plan import require, sha
from socialrsi.experiments.socialexec_study import design

COUNT = 24
NAMESPACE = "socialexec_20261225_extra_dev_v1"
ROLES = ("seeker", "hider")


def _seed(index):
    return 240_000_000 + int(sha(f"{NAMESPACE}/rhs/{index}")[:12], 16) % 100_000_000


def _spec(seed):
    return RHSSeedSpec(f"custom_{seed}", seed, "custom")


def panel(seeds=COUNT, mode="paired"):
    require(type(seeds) is int and 1 <= seeds <= COUNT, "invalid development seed count")
    require(mode in ("paired", "shadow", "free"), "unknown mode")
    require(DEFAULT_SPLITS_PATH.is_file(), "native split index missing")
    selected, templates = design.programs()
    policy = replace(SOCIAL_TOM_BUDGET_POLICY, max_model_calls_per_turn=design.MAX_CALLS,
                     max_tool_calls_per_turn=design.MAX_TOOLS, max_private_steps_per_turn=design.MAX_TOOLS,
                     max_tokens_per_call=design.MAX_TOKENS, max_total_tokens_per_turn=None)
    jobs = []
    for index in range(seeds):
        seed = _seed(index)
        spec = _spec(seed)
        for role in ROLES:
            i = len(jobs)
            case = f"R{i + 1:03d}"
            task = SocialTomEpisode(
                benchmark="rhs", protocol_version=RepeatedHideSeekAdapter.protocol_version,
                split="screen", item_id=spec.seed_id, cluster_key=spec.seed_id,
                evaluated_seat=role, other_roles="ToM2", env_seed=seed, repeat=0,
                arm="Program", arm_alias="Program", model=design.MODEL, effort=design.EFFORT,
                run_mode="study_development", opening_sha256=spec.opening_sha256(),
                item_payload={"env_seed": seed}, initial_workspace=templates["rhs"], budget_policy=policy,
            )
            info = dict(condition=case, part="extension", origin="extra_development", native_split="custom",
                        namespace=NAMESPACE, unit_index=index + 1, benchmark="rhs", protocol=task.protocol_version,
                        split="screen", base_unit=task.item_id, seat=role, partner=task.other_roles,
                        environment_seed=str(seed), repeat="0", program_sha256=task.initial_workspace.sha256,
                        arm="Program", online="0", opening=task.opening_sha256, pair_key=task.pair_key,
                        program_file=selected["rhs"]["file_sha256"])
            # Alternate the leading arm across roles and seeds, independently of results.
            arms = "FS" if (index + i) % 2 == 0 else "SF"
            if mode != "paired":
                arms = "S" if mode == "shadow" else "F"
            jobs.append((arms, design.Job(case + "/Program", "Program", case, info, task)))
    require(len({j.data.pair_key for _, j in jobs}) == 2 * seeds
            and len({j.data.opening_sha256 for _, j in jobs}) == seeds, "duplicate opening")
    return jobs


@contextmanager
def opening(task):
    """Initialize a native custom scenario. Never pass a published item ID to initialize."""
    seed, seat = task.env_seed, task.evaluated_seat
    spec = _spec(seed)
    require(DEFAULT_SPLITS_PATH.is_file() and task.benchmark == "rhs" and seat in ROLES
            and seed in {_seed(i) for i in range(COUNT)} and task.other_roles == "ToM2"
            and task.split == "screen" and task.repeat == 0 and task.run_mode == "study_development"
            and task.item_id == task.cluster_key == spec.seed_id
            and task.item_payload == {"env_seed": seed} and task.opening_sha256 == spec.opening_sha256(),
            "foreign development opening")
    game = RepeatedHideSeekAdapter()
    require(task.protocol_version == game.protocol_version, "native protocol changed")
    state = game.initialize(dict(env_seed=seed, evaluated_seat=seat, other_roles=task.other_roles), seed=seed)
    try:
        require(state.seed_spec == spec and state.seed == seed and state.opponent_name == task.other_roles
                and game.evaluated_seat(state) == seat and game.current_actor(state) == seat,
                "native opening mismatch")
        yield game, state
    finally:
        game.close_state(state)
