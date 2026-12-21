"""Formal controls, bounded native calculations and the private tool boundary."""
from copy import deepcopy
from dataclasses import replace
from itertools import product
import json
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom import (
    METHOD_DOMAIN_TOOLS, METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN,
    SOCIALEXEC_CONTROLS, SOCIAL_TOM_BUDGET_POLICY, build_social_tom_agent, resolve_method_id,
)
from socialrsi.agents.social_tom.workspace_c import workspace_episode_metrics
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite
from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.storage import append_jsonl_atomic
from socialrsi.workspace.domain import query


@pytest.mark.parametrize("experiment", (ct, hanabi, rhs))
def test_controls_same_pairs_and_frozen_schemas(monkeypatch, experiment):
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "workspace_image")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "engine_image")
    args = SimpleNamespace(split="smoke", limit=1, roles=["seeker"], seats=["P0"],
                           opponents=["WSLS" if experiment is rhs else "ToM0"], partners=["hle_simple"])
    assert not {METHOD_DOMAIN_TOOLS, METHOD_SOCIALEXEC_DOMAIN} & {t.arm for t in experiment.plan(args)}
    args.arms = ["A", "DomainTools", "SocialExec", "SocialExec+Domain"]
    episodes = experiment.plan(args)
    assert len(episodes) == 4 and {t.arm for t in episodes} == set(SOCIALEXEC_CONTROLS)
    assert len({t.pair_key for t in episodes}) == len({t.opening_sha256 for t in episodes}) == 1
    m = experiment.build_manifest(episodes)
    assert set(m["domain_tools"]["tools"]) == {m["benchmark"]}
    assert m["shell_workspaces"][METHOD_SOCIALEXEC_DOMAIN] == m["shell_workspaces"][METHOD_SOCIALEXEC]
    assert "src/socialrsi/workspace/domain.py" in m["hashes"]
    assert "src/socialrsi/workspace/shell_lib/w/pool.py" in m["hashes"]
    args.arms = ["DomainTools"]
    m = experiment.build_manifest(experiment.plan(args))
    assert m["docker_image"] is None and not m["shell_workspaces"]
    with pytest.raises(ValueError):
        resolve_method_id("DomainTools", benchmark="craft")


@pytest.mark.parametrize("board", ["ct_b32", "ct_b45"])
def test_ct_every_allocation_matches_native_for_both_goals(board):
    adapter = ct.ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": board}, seed=1)
    game = state.game
    for pid in (0, 1):
        c = adapter.shell_projection(state, f"P{pid}", 1)["parameters"]
        assert "opponent_goal" not in c
        holdings = list(product(*(range(b + 1) for b in c["total_chip_pool"])))
        rows = []
        for offset in range(0, len(holdings), 24):
            page = query("ct", c, {"offset": offset})
            assert page["count"] == len(holdings)
            rows.extend(page["holdings_and_utility"])
        assert [h for h, _ in rows] == holdings
        for h, utility in rows:
            index = type(game).convert_chips(list(h), game.bin_max)
            assert game.utility_function[game.locations[pid]][index] == utility
        own, = query("ct", c, {"holdings": [c["own_initial_chips"]]})["rows"]
        assert own["gain"] == 0
        pos = (2, 2)
        chips = list(own["holding"])
        for r, col in own["entered"]:
            assert abs(r - pos[0]) + abs(col - pos[1]) == 1
            chips[c["board"][r][col]] -= 1
            assert min(chips) >= 0
            pos = r, col
        with pytest.raises(ValueError):
            query("ct", c, {"holdings": [[8] * 5]})


def test_hand_joint_conditioning_and_complement_of_hint():
    # R0, R1, B0, B1 have one copy each. The last slot must be red.
    c = dict(rank_copies=[2, 1], fireworks={"R": 1, "B": 0}, partner_hand=[],
             discard_pile=[dict(color="B", rank=0)], deck_size=2, own_card_knowledge=[
                 dict(plausible_colors=["R", "B"], plausible_ranks=[0, 1]),
                 dict(plausible_colors=["R"], plausible_ranks=[0, 1])])
    before = deepcopy(c)
    out = query("hanabi", c, {"slot": 0})
    assert out["probability"] == pytest.approx({"R0": 1/6, "R1": 1/6, "B0": 1/3, "B1": 1/3})
    assert query("hanabi", c, {"slot": 0, "hint": "R", "touched": [1]})["probability"] == {"B0": .5, "B1": .5}
    assert query("hanabi", c, {"slot": 1, "hint": "0", "touched": [0]})["probability"] == {"R1": 1}
    assert c == before
    for args in ({"hint": "B", "touched": [1]}, {"hint": "0"}, {"slot": 2}, {"touched": [0, 0]}):
        with pytest.raises(ValueError):
            query("hanabi", c, args)


def test_rhs_lag_uses_only_preceding_rounds():
    c = {"round_history": [dict(my_choice=x, opponent_choice=y) for x, y in [(1, 0), (1, 1), (0, 1), (1, 0)]]}
    assert query("rhs", c, {"field": "my_choice"})["opponent_counts"] == {1: [0, 2], 0: [1, 0]}
    assert query("rhs", c, {"lag": 2, "last": 1})["opponent_counts"] == {0: [0, 0], 1: [1, 0]}
    assert query("rhs", {"round_history": []}, {})["latest_condition"] is None
    for args in ({"lag": True}, {"lag": 0}, {"field": "q_truth"}, {"command": "pwd"}, [], {"last": 51}):
        with pytest.raises(ValueError):
            query("rhs", c, args)


@pytest.mark.parametrize("clue", [{}, {"hint": "R", "touched": [0, 2]}])
def test_all_slots_reconstructs_every_single_query(clue):
    c = dict(rank_copies=[2, 1], fireworks={"R": 0, "B": 0}, partner_hand=[],
             discard_pile=[], deck_size=3, own_card_knowledge=[
                 dict(plausible_colors=["R", "B"], plausible_ranks=[0, 1]) for _ in range(3)])
    grouped = query("hanabi", c, {"all_slots": True, **clue})
    groups = grouped.pop("groups")
    assert grouped == query("hanabi", c, clue)
    assert [g["slots"] for g in groups] == ([[0, 2], [1]] if clue else [[0, 1, 2]])
    for group in groups:
        for i in group["slots"]:
            single = query("hanabi", c, {"slot": i, **clue})
            assert single == {**grouped, "slot": i, "probability": group["probability"]}
    for args in ({"slot": 0, "all_slots": True}, {"all_slots": 1}, {"all_slots": "true"}):
        with pytest.raises(ValueError):
            query("hanabi", c, args)


@pytest.mark.parametrize("arm", ["DomainTools", "SocialExec+Domain"])
def test_domain_cannot_execute_code_or_choose_action(arm):
    calls = []
    def model(model, system, messages, tools, **kwargs):
        calls.append((system, messages, tools))
        if len(calls) == 1:
            assert [t["name"] for t in tools] == (["domain"] if arm == "DomainTools" else ["bash", "domain"])
            return dict(text='{"action":1}', finish_reason="tool_calls", usage={}, tool_calls=[
                dict(id="1", name="domain", input={"command": "pwd"}),
                dict(id="2", name="domain", input={"field": "my_choice"}),
                dict(id="3", name="bash", input={"command": "pwd"})])
        assert not tools
        assert "opponent_counts" in str(messages)
        return dict(text='{"action":0}', finish_reason="stop", usage={})

    agent = build_social_tom_agent(method_id=arm, benchmark="rhs", episode_key="test", seat_name="seeker",
                                   call_model=model, model="fake", budget_policy=replace(
                                       SOCIAL_TOM_BUDGET_POLICY, max_tool_calls_per_turn=2))
    agent.workspace.backend = None  # any accidental dispatch would fail
    state = SimpleNamespace(round_no=2, evaluated_role="seeker", cumulative_payoff=1,
                            opponent_name="SECRET", events=[], history=[
                                dict(round=1, eval_choice=1, opp_choice=1, eval_payoff=1, q_truth=.51111)])
    out = agent.decide_turn(adapter=rhs.RepeatedHideSeekAdapter(), state=state, seat_name="seeker",
                            turn_idx=2, tag_prefix="fake")
    assert out.action.payload == {"action": 0} and out.audit["post_exec_action_changed"] is True
    assert out.budget["tool_calls"] == 2 and len(calls) == 2
    stats = workspace_episode_metrics([{"audit": out.audit}])
    assert stats["domain_calls"] == 2 and stats["domain_errors"] == 1
    assert stats["domain_evidence_delivered"] == 1 and stats["total_bash_calls"] == 0
    assert "SECRET" not in str(calls) and "0.51111" not in str(calls)
    if arm == "DomainTools":
        assert "bash" not in calls[0][0].lower()


def test_missing_cache_is_excluded_from_denominator(tmp_path):
    for usage in (dict(input_tokens=50, cached_input_tokens=30), dict(input_tokens=100)):
        append_jsonl_atomic(tmp_path / "requests.jsonl",
                            dict(record_key="a", ok=True, model="fake", usage={**usage, "output_tokens": 1}))
    report = usage_report(tmp_path)
    assert report["input_tokens"] == 150 and report["cache_reported_input_tokens"] == 50
    assert report["cached_input_tokens"] == 30 and report["uncached_input_tokens"] == 20


def test_interaction_requires_complete_four_way_pairing():
    from socialrsi.analysis.social_tom_summary import _four_way
    aliases = ("A", "DomainTools", "SocialExec", "SocialExec+Domain")
    rows = {("x", arm): {"primary_score": score}
            for arm, score in zip(SOCIALEXEC_CONTROLS, (1, 2, 4, 8), strict=True)}
    rows["y", METHOD_SOCIALEXEC_DOMAIN] = {"primary_score": 900}
    stats = _four_way(SOCIALEXEC_CONTROLS, ["x", "y"], rows, aliases)
    assert stats["units"] == 1
    assert stats["mean_differences"]["(SocialExec+Domain-DomainTools)-(SocialExec-A)"] == 3


@pytest.mark.parametrize("factory", [ct.make_scripted_ct_model, rhs.make_scripted_rhs_model,
                                     hanabi.make_scripted_hanabi_model])
@pytest.mark.parametrize("combined", [False, True])
def test_offline_probe_respects_control_tools(factory, combined):
    tools = [{"name": "domain"}]
    if combined:
        tools.insert(0, {"name": "bash"})
    result = factory()("fake", "private", [{"role": "user", "content": "Current round: 1 / 50"}],
                       tools=tools, tag="test/t1_bash")
    assert {t["name"] for t in result["tool_calls"]} == {t["name"] for t in tools}
