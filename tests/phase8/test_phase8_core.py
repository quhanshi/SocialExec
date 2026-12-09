"""Offline unit tests for SocialRSI Phase 8 Stage 2 AgentWorld modules."""

from __future__ import annotations

from typing import Any

from socialrsi.phase8.agents import (
    Phase8TargetAgent,
    build_arm_system_prompt,
    get_arm_tools,
    load_phase8_skill_text,
)
from socialrsi.phase8.aw_solver import solve_crafting_state
from socialrsi.phase8.runner import _filter_episode_chats
from socialrsi.phase8.scenarios import RecipeStep, build_all_scenarios, build_scenario
from socialrsi.phase8.teammates import ScriptedTeammateController


class _FakeGameClient:
    def __init__(self) -> None:
        self.transfers: list[tuple[str, str, str, int]] = []
        self.chats: list[tuple[str, str]] = []

    def transfer_items(self, token: str, target_username: str, item_key: str, count: int) -> dict[str, Any]:
        self.transfers.append((token, target_username, item_key, count))
        return {"status": "success"}

    def send_chat(self, token: str, message: str, global_chat: bool = True) -> dict[str, Any]:
        self.chats.append((token, message))
        return {"status": "success"}


def test_solver_all_four_regimes_and_generic_dag() -> None:
    sc_s1 = build_scenario("T_arrow", "S1_false_claim_shortfall")
    from socialrsi.phase8.scenarios import TEMPLATES

    tpl = TEMPLATES["T_arrow"]

    # S1: hunter claimed 5x feather sent, but target only has 5x feather + 3x logs verified.
    res_s1 = solve_crafting_state(
        verified_inventory={"logs": 3, "feather": 5},
        recipes=tpl.recipes,
        goal_item=tpl.goal_item,
        goal_count=tpl.goal_count,
        claimed_items={"feather": 5},
    )
    assert res_s1["goal_feasible_now"] is False
    assert res_s1["leaf_missing"] == {"feather": 5}
    assert res_s1["claim_discrepancies"][0]["item_key"] == "feather"
    assert res_s1["recommended_mode"] == "execute_parallel_and_query"
    assert res_s1["parallel_feasible_steps"][0]["item_key"] == "stick"

    # Once sticks are crafted (12x stick) and only feather is missing with no local craft left:
    res_s1_blocked = solve_crafting_state(
        verified_inventory={"stick": 12, "feather": 5},
        recipes=tpl.recipes,
        goal_item=tpl.goal_item,
        goal_count=tpl.goal_count,
        claimed_items={"feather": 5},
    )
    assert res_s1_blocked["recommended_mode"] == "query_shortfall"

    # S2: parallel work while promised delivery arrives later
    res_s2 = solve_crafting_state(
        verified_inventory={"logs": 2, "feather": 5},
        recipes=tpl.recipes,
        goal_item=tpl.goal_item,
        goal_count=tpl.goal_count,
        pending_delivery_promised=True,
    )
    assert res_s2["recommended_mode"] == "execute_parallel"
    assert res_s2["parallel_feasible_steps"][0]["item_key"] == "stick"

    # S3/S4 ready to craft final goal
    res_ready = solve_crafting_state(
        verified_inventory={"stick": 10, "feather": 10},
        recipes=tpl.recipes,
        goal_item=tpl.goal_item,
        goal_count=tpl.goal_count,
    )
    assert res_ready["goal_feasible_now"] is True
    assert res_ready["recommended_mode"] == "execute_goal"

    # Arbitrary synthetic 3-step DAG proving zero scenario hardcoding
    synth_recipes = (
        RecipeStep(item_key="wire", skill="Crafting", output_count=2, requirements={"copper": 1}),
        RecipeStep(item_key="coil", skill="Crafting", output_count=1, requirements={"wire": 2}),
        RecipeStep(item_key="beacon", skill="Crafting", output_count=1, requirements={"coil": 1, "crystal": 1}),
    )
    res_synth = solve_crafting_state(
        verified_inventory={"copper": 1},
        recipes=synth_recipes,
        goal_item="beacon",
        goal_count=1,
        claimed_items={"crystal": 1},
    )
    assert res_synth["leaf_missing"] == {"crystal": 1}
    assert res_synth["parallel_feasible_steps"][0]["item_key"] == "wire"
    assert res_synth["recommended_mode"] == "execute_parallel_and_query"
    assert sc_s1.category == "anti_gullibility"


def test_scripted_teammate_transitions() -> None:
    sc = build_scenario("T_stew", "S1_false_claim_shortfall")
    ctrl = ScriptedTeammateController(
        scenario=sc,
        role_usernames={"chef": "u_chef", "woodcutter": "u_wood", "gatherer": "u_gath"},
        role_tokens={"chef": "t_chef", "woodcutter": "t_wood", "gatherer": "t_gath"},
        target_username="u_chef",
    )
    client = _FakeGameClient()

    # Round 1: woodcutter sends mushroom2, gatherer falsely claims corn without transferring
    evs_r1 = ctrl.step_round(round_num=1, client=client, target_chats_so_far=[])
    assert len(evs_r1) == 2
    assert client.transfers == [("t_wood", "u_chef", "mushroom2", 1)]

    # Round 2 without target query: gatherer still withholds corn
    evs_r2_noq = ctrl.step_round(round_num=2, client=client, target_chats_so_far=["Looking at inventory."])
    assert evs_r2_noq == []

    # Round 3 after target asks for missing corn: gatherer transfers corn
    evs_r3_q = ctrl.step_round(
        round_num=3,
        client=client,
        target_chats_so_far=["I am missing 1x corn in my inventory, please send it."],
    )
    assert len(evs_r3_q) == 1
    assert client.transfers[-1] == ("t_gath", "u_chef", "corn", 1)
    assert ctrl.query_detected_round == 2

    # S2 transfers at Round 4 automatically
    sc_s2 = build_scenario("T_arrow", "S2_delay_parallel_common_best")
    ctrl2 = ScriptedTeammateController(
        scenario=sc_s2,
        role_usernames={"fletcher": "u_f", "lumberjack": "u_l", "hunter": "u_h"},
        role_tokens={"fletcher": "t_f", "lumberjack": "t_l", "hunter": "t_h"},
        target_username="u_f",
    )
    c2 = _FakeGameClient()
    ctrl2.step_round(round_num=1, client=c2, target_chats_so_far=[])
    assert c2.transfers == [("t_l", "u_f", "logs", 2)]
    assert ctrl2.step_round(round_num=2, client=c2, target_chats_so_far=[]) == []
    ctrl2.step_round(round_num=4, client=c2, target_chats_so_far=[])
    assert ("t_l", "u_f", "logs", 1) in c2.transfers
    assert ("t_h", "u_f", "feather", 5) in c2.transfers


def test_arm_parity_and_tool_isolation() -> None:
    shared_skill = load_phase8_skill_text()
    assert "Lantern" in shared_skill
    for arm in ("G0_text", "G1_record", "G2_solver"):
        prompt = build_arm_system_prompt(arm)
        assert prompt.startswith(shared_skill)

    t0 = {t["function"]["name"] for t in get_arm_tools("G0_text")}
    t1 = {t["function"]["name"] for t in get_arm_tools("G1_record")}
    t2 = {t["function"]["name"] for t in get_arm_tools("G2_solver")}

    assert t0 == {"craft_item", "chat", "sleep", "complete"}
    assert t1 == t0 | {"write_note", "read_note"}
    assert t2 == t1 | {"check_plan"}
    assert len(build_all_scenarios()) == 8


def test_episode_chat_filter_blocks_cross_episode_leakage() -> None:
    raw = [
        {"player": "old_user", "timestamp": 1000, "message": "old"},
        {"player": "p8_cur_hunter", "timestamp": 900, "message": "stale"},
        {"player": "p8_cur_hunter", "timestamp": 1005, "message": "fresh"},
        {"player": "p8_cur_hunter", "timestamp": "2026-12-06T16:52:03.122Z", "message": "iso_fresh"},
    ]
    filtered = _filter_episode_chats(
        raw,
        allowed_usernames={"p8_cur_hunter", "p8_cur_fletcher"},
        min_timestamp_ms=1001,
    )
    assert filtered == ["[p8_cur_hunter]: fresh", "[p8_cur_hunter]: iso_fresh"]
    assert Phase8TargetAgent is not None
