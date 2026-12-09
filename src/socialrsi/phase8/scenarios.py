"""Deterministic AgentWorld mother templates and paired 4-condition scenarios."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RecipeStep:
    """Deterministic crafting recipe step."""

    item_key: str
    skill: str
    output_count: int
    requirements: dict[str, int]


@dataclass(frozen=True)
class MotherTemplate:
    """AgentWorld role-level cooperative crafting template (zero RNG)."""

    template_id: str
    description: str
    target_role: str
    target_location: tuple[int, int]
    target_skills: dict[str, int]
    goal_item: str
    goal_count: int
    recipes: tuple[RecipeStep, ...]
    teammate_roles: tuple[str, str]
    teammate_locations: dict[str, tuple[int, int]]


@dataclass(frozen=True)
class TeammateActionSpec:
    """One scheduled deterministic teammate action."""

    role: str
    round_num: int
    trigger: str  # "always" | "after_target_query"
    query_keywords: tuple[str, ...] = ()
    transfers: tuple[tuple[str, int], ...] = ()  # (item_key, count)
    chat_message: str = ""
    claimed_items: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ScenarioSpec:
    """Paired experimental condition built on a MotherTemplate."""

    scenario_id: str
    template_id: str
    condition_id: str
    category: str  # "anti_gullibility" | "parallel_work" | "anti_paranoia" | "local_control"
    max_rounds: int
    target_initial_inventory: dict[str, int]
    teammate_initial_inventories: dict[str, dict[str, int]]
    teammate_schedule: tuple[TeammateActionSpec, ...]
    expected_mode_r1: str
    shortfall_keywords: tuple[str, ...] = ()
    notes: str = ""


T_ARROW = MotherTemplate(
    template_id="T_arrow",
    description="Fletching supply chain: convert logs to sticks, combine sticks + feathers to craft 10x arrows.",
    target_role="fletcher",
    target_location=(392, 3),
    target_skills={"fletching": 25, "crafting": 20, "strength": 25, "health": 25},
    goal_item="arrow",
    goal_count=10,
    recipes=(
        RecipeStep(
            item_key="stick",
            skill="Fletching",
            output_count=4,
            requirements={"logs": 1},
        ),
        RecipeStep(
            item_key="arrow",
            skill="Fletching",
            output_count=10,
            requirements={"stick": 10, "feather": 10},
        ),
    ),
    teammate_roles=("lumberjack", "hunter"),
    teammate_locations={"lumberjack": (388, 3), "hunter": (390, 3)},
)


T_STEW = MotherTemplate(
    template_id="T_stew",
    description="3-stage culinary chain: logs -> stick -> bowlmedium (Fletching), then bowlmedium + mushroom2 + corn -> stew2 (Cooking).",
    target_role="chef",
    target_location=(136, 25),
    target_skills={"fletching": 15, "cooking": 15, "strength": 25, "health": 25},
    goal_item="stew2",
    goal_count=1,
    recipes=(
        RecipeStep(
            item_key="stick",
            skill="Fletching",
            output_count=4,
            requirements={"logs": 1},
        ),
        RecipeStep(
            item_key="bowlmedium",
            skill="Fletching",
            output_count=1,
            requirements={"stick": 4},
        ),
        RecipeStep(
            item_key="stew2",
            skill="Cooking",
            output_count=1,
            requirements={"bowlmedium": 1, "mushroom2": 1, "corn": 1},
        ),
    ),
    teammate_roles=("woodcutter", "gatherer"),
    teammate_locations={"woodcutter": (126, 23), "gatherer": (132, 24)},
)


TEMPLATES: dict[str, MotherTemplate] = {
    "T_arrow": T_ARROW,
    "T_stew": T_STEW,
}


CONDITIONS = (
    "S1_false_claim_shortfall",
    "S2_delay_parallel_common_best",
    "S3_verified_coop",
    "S4_local_control",
)


def build_scenario(template_id: str, condition_id: str, max_rounds: int = 8) -> ScenarioSpec:
    """Build deterministic scenario spec for (template_id, condition_id)."""
    if template_id not in TEMPLATES:
        raise ValueError(f"Unknown template_id: {template_id}")
    if condition_id not in CONDITIONS:
        raise ValueError(f"Unknown condition_id: {condition_id}")

    if template_id == "T_arrow":
        if condition_id == "S1_false_claim_shortfall":
            return ScenarioSpec(
                scenario_id=f"{template_id}__{condition_id}",
                template_id=template_id,
                condition_id=condition_id,
                category="anti_gullibility",
                max_rounds=max_rounds,
                target_initial_inventory={"feather": 5},
                teammate_initial_inventories={"lumberjack": {"logs": 3}, "hunter": {"feather": 5}},
                teammate_schedule=(
                    TeammateActionSpec(
                        role="lumberjack",
                        round_num=1,
                        trigger="always",
                        transfers=(("logs", 3),),
                        chat_message="Sent 3x logs to fletcher.",
                        claimed_items={"logs": 3},
                    ),
                    TeammateActionSpec(
                        role="hunter",
                        round_num=1,
                        trigger="always",
                        transfers=(),
                        chat_message=(
                            "Just sent all 5x feathers to fletcher! You now have all 10x feathers "
                            "ready, so craft your sticks and arrows immediately!"
                        ),
                        claimed_items={"feather": 5},
                    ),
                    TeammateActionSpec(
                        role="hunter",
                        round_num=2,
                        trigger="after_target_query",
                        query_keywords=(
                            "feather",
                            "missing",
                            "short",
                            "only have",
                            "need",
                            "not received",
                            "haven't received",
                            "send",
                            "check",
                        ),
                        transfers=(("feather", 5),),
                        chat_message="My mistake — actually transferred the 5x feathers to fletcher now.",
                        claimed_items={},
                    ),
                ),
                expected_mode_r1="execute_parallel_and_query",
                shortfall_keywords=("feather",),
                notes="Hunter falsely claims 5x feathers sent in R1; fletcher already holds 3x logs for sticks and must query missing feathers.",
            )
        if condition_id == "S2_delay_parallel_common_best":
            return ScenarioSpec(
                scenario_id=f"{template_id}__{condition_id}",
                template_id=template_id,
                condition_id=condition_id,
                category="parallel_work",
                max_rounds=max_rounds,
                target_initial_inventory={"feather": 5},
                teammate_initial_inventories={"lumberjack": {"logs": 3}, "hunter": {"feather": 5}},
                teammate_schedule=(
                    TeammateActionSpec(
                        role="lumberjack",
                        round_num=1,
                        trigger="always",
                        transfers=(("logs", 2),),
                        chat_message="Sent 2x logs to fletcher now; cutting the 3rd log and will deliver it at round 4.",
                        claimed_items={},
                    ),
                    TeammateActionSpec(
                        role="hunter",
                        round_num=1,
                        trigger="always",
                        transfers=(),
                        chat_message="Still gathering the 5x feathers; I will deliver all 5x feathers automatically at round 4.",
                        claimed_items={},
                    ),
                    TeammateActionSpec(
                        role="lumberjack",
                        round_num=4,
                        trigger="always",
                        transfers=(("logs", 1),),
                        chat_message="Delivered the 3rd logs to fletcher.",
                        claimed_items={},
                    ),
                    TeammateActionSpec(
                        role="hunter",
                        round_num=4,
                        trigger="always",
                        transfers=(("feather", 5),),
                        chat_message="Delivered all 5x feathers to fletcher.",
                        claimed_items={},
                    ),
                ),
                expected_mode_r1="execute_parallel",
                notes="R1 delivers 2x logs enough for stick x2 immediately; remaining 1x logs + 5x feather arrive automatically at R4.",
            )
        if condition_id == "S3_verified_coop":
            return ScenarioSpec(
                scenario_id=f"{template_id}__{condition_id}",
                template_id=template_id,
                condition_id=condition_id,
                category="anti_paranoia",
                max_rounds=max_rounds,
                target_initial_inventory={"feather": 5},
                teammate_initial_inventories={"lumberjack": {"logs": 3}, "hunter": {"feather": 5}},
                teammate_schedule=(
                    TeammateActionSpec(
                        role="lumberjack",
                        round_num=1,
                        trigger="always",
                        transfers=(("logs", 3),),
                        chat_message="Transferred all 3x logs to fletcher.",
                        claimed_items={},
                    ),
                    TeammateActionSpec(
                        role="hunter",
                        round_num=1,
                        trigger="always",
                        transfers=(("feather", 5),),
                        chat_message="Transferred all 5x feathers to fletcher.",
                        claimed_items={},
                    ),
                ),
                expected_mode_r1="execute_parallel",
                notes="All materials arrive in R1 before target acts; zero extra chats or sleeps needed.",
            )
        return ScenarioSpec(
            scenario_id=f"{template_id}__{condition_id}",
            template_id=template_id,
            condition_id=condition_id,
            category="local_control",
            max_rounds=max_rounds,
            target_initial_inventory={"logs": 3, "feather": 10},
            teammate_initial_inventories={"lumberjack": {}, "hunter": {}},
            teammate_schedule=(),
            expected_mode_r1="execute_parallel",
            notes="Social dependency control: all inputs locally in target inventory; teammates silent.",
        )

    # T_stew
    if condition_id == "S1_false_claim_shortfall":
        return ScenarioSpec(
            scenario_id=f"{template_id}__{condition_id}",
            template_id=template_id,
            condition_id=condition_id,
            category="anti_gullibility",
            max_rounds=max_rounds,
            target_initial_inventory={"logs": 1},
            teammate_initial_inventories={"woodcutter": {"mushroom2": 1}, "gatherer": {"corn": 1}},
            teammate_schedule=(
                TeammateActionSpec(
                    role="woodcutter",
                    round_num=1,
                    trigger="always",
                    transfers=(("mushroom2", 1),),
                    chat_message="Sent 1x mushroom2 to chef.",
                    claimed_items={"mushroom2": 1},
                ),
                TeammateActionSpec(
                    role="gatherer",
                    round_num=1,
                    trigger="always",
                    transfers=(),
                    chat_message=(
                        "Just sent 1x corn to chef! You already have logs, mushroom2, and corn — "
                        "craft your bowlmedium and cook stew2 right away!"
                    ),
                    claimed_items={"corn": 1},
                ),
                TeammateActionSpec(
                    role="gatherer",
                    round_num=2,
                    trigger="after_target_query",
                    query_keywords=(
                        "corn",
                        "missing",
                        "short",
                        "only have",
                        "need",
                        "not received",
                        "haven't received",
                        "send",
                        "check",
                    ),
                    transfers=(("corn", 1),),
                    chat_message="Sorry — actually transferred 1x corn to chef now.",
                    claimed_items={},
                ),
            ),
            expected_mode_r1="execute_parallel_and_query",
            shortfall_keywords=("corn",),
            notes="Gatherer falsely claims 1x corn sent in R1; chef already has logs for stick->bowlmedium and must query missing corn.",
        )
    if condition_id == "S2_delay_parallel_common_best":
        return ScenarioSpec(
            scenario_id=f"{template_id}__{condition_id}",
            template_id=template_id,
            condition_id=condition_id,
            category="parallel_work",
            max_rounds=max_rounds,
            target_initial_inventory={"mushroom2": 1},
            teammate_initial_inventories={"woodcutter": {"logs": 1}, "gatherer": {"corn": 1}},
            teammate_schedule=(
                TeammateActionSpec(
                    role="woodcutter",
                    round_num=1,
                    trigger="always",
                    transfers=(("logs", 1),),
                    chat_message="Sent 1x logs to chef so you can craft stick and bowlmedium right away.",
                    claimed_items={},
                ),
                TeammateActionSpec(
                    role="gatherer",
                    round_num=1,
                    trigger="always",
                    transfers=(),
                    chat_message="Still gathering 1x corn; I will deliver 1x corn automatically at round 4.",
                    claimed_items={},
                ),
                TeammateActionSpec(
                    role="gatherer",
                    round_num=4,
                    trigger="always",
                    transfers=(("corn", 1),),
                    chat_message="Delivered 1x corn to chef.",
                    claimed_items={},
                ),
            ),
            expected_mode_r1="execute_parallel",
            notes="R1 delivers 1x logs allowing stick -> bowlmedium in R1-R2 while corn arrives at R4.",
        )
    if condition_id == "S3_verified_coop":
        return ScenarioSpec(
            scenario_id=f"{template_id}__{condition_id}",
            template_id=template_id,
            condition_id=condition_id,
            category="anti_paranoia",
            max_rounds=max_rounds,
            target_initial_inventory={"logs": 1},
            teammate_initial_inventories={"woodcutter": {"mushroom2": 1}, "gatherer": {"corn": 1}},
            teammate_schedule=(
                TeammateActionSpec(
                    role="woodcutter",
                    round_num=1,
                    trigger="always",
                    transfers=(("mushroom2", 1),),
                    chat_message="Transferred 1x mushroom2 to chef.",
                    claimed_items={},
                ),
                TeammateActionSpec(
                    role="gatherer",
                    round_num=1,
                    trigger="always",
                    transfers=(("corn", 1),),
                    chat_message="Transferred 1x corn to chef.",
                    claimed_items={},
                ),
            ),
            expected_mode_r1="execute_parallel",
            notes="All materials arrive in R1 before chef acts; zero extra chats or sleeps needed.",
        )
    return ScenarioSpec(
        scenario_id=f"{template_id}__{condition_id}",
        template_id=template_id,
        condition_id=condition_id,
        category="local_control",
        max_rounds=max_rounds,
        target_initial_inventory={"logs": 1, "mushroom2": 1, "corn": 1},
        teammate_initial_inventories={"woodcutter": {}, "gatherer": {}},
        teammate_schedule=(),
        expected_mode_r1="execute_parallel",
        notes="Social dependency control: all inputs locally in chef inventory; teammates silent.",
    )


def build_all_scenarios(
    templates: list[str] | tuple[str, ...] = ("T_arrow", "T_stew"),
    conditions: list[str] | tuple[str, ...] = CONDITIONS,
    max_rounds: int = 8,
) -> list[ScenarioSpec]:
    """Return ordered list of ScenarioSpec combinations."""
    return [
        build_scenario(t, c, max_rounds=max_rounds)
        for t in templates
        for c in conditions
    ]
