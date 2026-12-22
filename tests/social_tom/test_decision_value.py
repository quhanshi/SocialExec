"""R18 decisions must be reproducible from visible history and remain advisory."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom.deliberation.concessions import Concessions, same_price
from socialrsi.agents.social_tom.deliberation.coordination import Coordination, incoming
from socialrsi.agents.social_tom.deliberation.decision_value import evidence_for
from socialrsi.agents.social_tom.deliberation.reciprocity import Reciprocity, pressure
from socialrsi.workspace import ct_offers
from tests.social_tom.test_deliberation_domain import trade_inputs
from tests.social_tom.test_domain_variants import _hanabi_opening
from tests.social_tom.test_review_controls import fixture


def public(pairs, role="seeker"):
    return dict(role=role, round_history=[dict(my_choice=a, opponent_choice=b) for a,b in pairs])


def inspect(checks):
    assert checks.reason(checks.suggestion) == ("", "")
    assert not checks.reject(checks.suggestion)
    assert 8 <= len(checks.excerpt) <= 180 and checks.excerpt in checks.note
    assert json.loads(json.dumps(checks.audit, allow_nan=False)) == checks.audit


def test_optional_domain_arm_and_no_action_override():
    for arm in ("A", "SocialExec", "DomainTools"):
        with pytest.raises(ValueError):
            fixture(arm, [0], revision=18)
    _, turn, messages = fixture("SocialExec+Domain", [1, 0, 0, 0], revision=18)
    first = turn(1)
    assert first.audit["deliberation"]["revision"] == 18
    assert first.audit["deliberation"]["visible_checks"]["candidate"] == {"action":0}
    assert first.action.payload == {"action":1}
    assert not first.audit["decision_review"]["shown"]
    turn(2)
    third = turn(3)
    assert third.action.payload == {"action":0}
    assert "private-name" not in str(messages) and "private-truth" not in str(messages)
    assert not third.audit.get("program_submitted")


def test_exact_lag_supersedes_response_and_maps_roles():
    pairs = [(0,0),(1,1),(1,0),(0,0)]
    for role,side in (("seeker",1),("hider",0)):
        view = public(pairs,role)
        c = Reciprocity(view)
        inspect(c)
        assert c.consensus == 1 and c.kind == "lag_response"
        assert c.suggestion == {"action":side}
        assert c.reason({"action":1-side})[0] == "opposite_objective"
        assert c.audit["response"] is None
        changed = dict(view, env_seed=9, opponent_name="private", q_truth=1)
        assert c.audit == evidence_for("rhs", {"parameters":changed}, None).audit


def test_counter_adjustment_switches_on_tie_and_respects_action_symmetry():
    for n in range(2, 9):
        pairs = [(int(i%3 != 0), int(i%2 == 1)) for i in range(n)]
        for role in ("seeker", "hider"):
            a,u = pressure(public(pairs)["round_history"],role)
            b,v = pressure(public([(1-i,1-j) for i,j in pairs])["round_history"],role)
            assert a == 1-b and u["index"] == -v["index"]
    c = Reciprocity(public([(0,0),(1,1)]))
    assert c.audit["response"]["index"] == 0 and c.suggestion == {"action":0}
    assert Reciprocity(public([(0,1),(1,0),(1,1)])).kind == "test_lag"
    inspect(c)


def test_review_requires_a_matching_observation_even_when_a_candidate_exists():
    # On history (0,0), (0,0), exposure favors switching. Fabricated evidence cannot force a change.
    _, turn, _ = fixture("SocialExec+Domain", [0,0,0,'{"action":1,"evidence":"invented support"}'], revision=18)
    turn(1)
    turn(2)
    last = turn(3)
    assert last.audit["decision_review"]["status"] == "unmatched_citation"
    assert last.action.payload == {"action":0}


def test_negotiation_removes_repeats_and_expiring_options():
    view = trade_inputs()
    view.update(max_actions=1)
    c = Concessions(view, [], "P0", ct_offers.catalogue(view, [], "P0"))
    inspect(c)
    assert c.suggestion == dict(action="withdraw")
    view.update(max_actions=10, actions_elapsed=3, can_accept=True, incoming_offer_for_me=[0,1,0,0,0])
    ask = dict(player="P1", action="propose", offer_for_actor=[1,0,0,0,0])
    sent = dict(player="P0", action="propose", offer_for_actor=[1,1,0,0,0])
    moves = [ask, sent, deepcopy(ask)]
    before = deepcopy((view, moves))
    workspace = SimpleNamespace(offer_data=ct_offers.catalogue(view, moves, "P0"))
    c = evidence_for("ct", dict(parameters=view, context=dict(seat="P0"), public_moves=moves), workspace)
    inspect(c)
    assert c.kind == "settle" and c.suggestion == {"action":"accept"}
    assert c.reason({"action":"withdraw"})[0] == "lower_certain_value"
    assert (view, moves) == before


def test_resource_swap_needs_new_coverage_at_equal_price(monkeypatch):
    old, new, initial, ask = (1,0), (0,1), (0,0), (1,1)
    views = ({old:0,new:1,initial:0,ask:2}, {old:0,new:0,initial:0,ask:2})
    monkeypatch.setattr("socialrsi.agents.social_tom.deliberation.concessions.preferences", lambda *a:views)
    view = dict(trade_inputs(), total_chip_pool=ask, opponent_initial_chips=initial)
    moves = [dict(player="P0",offer_for_actor=new), dict(player="P1",offer_for_actor=ask)]
    # Proposals are expressed in the focal actor's coordinates.
    row = dict(holding=list(old), net=10, better=1, countered=0)
    rows = {new:dict(row,holding=list(new),countered=1),old:row}
    assert same_price(view,moves,"P0",rows)["rescued"] == 1
    row["net"] = 9
    assert same_price(view,moves,"P0",rows) is None
    row.update(net=10,countered=1)
    assert same_price(view,moves,"P0",rows) is None


def test_clue_guarantee_and_secure_play_are_distinct():
    v = _hanabi_opening().view.extra_visible
    before = deepcopy(v)
    c = Coordination(v, [])
    inspect(c)
    assert c.kind == "enable_play" and c.suggestion["rank"] == 0
    assert c.audit["best_clue"]["ready"] == list(range(5)) and v == before
    v["own_card_knowledge"][1].update(rank=0, plausible_ranks=[0])
    clue = dict(action_type="REVEAL_RANK", rank=0, target_offset=1)
    c = Coordination(v, [dict(move=clue)])
    assert c.kind == "secure_play" and c.suggestion == dict(action_type="PLAY",card_index=1)
    assert c.audit["touched"] == [1] and incoming(v["own_card_knowledge"], {}) == []
    inspect(c)


def test_last_life_and_positive_clue_do_not_license_an_uncertain_play():
    v = _hanabi_opening().view.extra_visible
    v.update(information_tokens=0, life_tokens=1)
    v["legal_moves"] = [dict(action_type=k,card_index=i) for k in ("PLAY","DISCARD") for i in range(5)]
    v["own_card_knowledge"][2].update(color="R",plausible_colors=["R"],plausible_ranks=[0,1])
    hint = dict(action_type="REVEAL_COLOR", color="R", target_offset=1)
    c = Coordination(v, [dict(move=hint)])
    assert c.probs[2] == .5 and c.suggestion["action_type"] == "DISCARD"
    assert c.suggestion["card_index"] != 2
    inspect(c)
    c = Coordination(dict(v,life_tokens=2), [dict(move=hint)])
    assert c.kind == "weigh_play" and c.suggestion["card_index"] == 2
    assert c.audit["risk_threshold"] == .5
    inspect(c)


def test_final_draw_and_final_partner_action_have_different_values():
    # Ten unplayed cards left, all rank 0/1. Another player just drew the last card.
    v = _hanabi_opening().view.extra_visible
    v.update(information_tokens=2, deck_size=0, rank_copies=[1,1])
    for k in v["own_card_knowledge"]+v["partner_card_knowledge"]:
        k.update(plausible_ranks=[0,1])
    v["partner_hand"][-1]["rank"] = 1
    v["legal_moves"].extend(dict(action_type="DISCARD",card_index=i) for i in range(5))
    v["legal_moves"].append(dict(action_type="REVEAL_RANK",rank=1,target_offset=1))
    after_draw = Coordination(v,[dict(move=dict(action_type="PLAY",card_index=0))])
    assert not after_draw.audit["last_chance"] and after_draw.kind == "enable_play"
    assert after_draw.suggestion["rank"] == 0
    # After our draw a clue from the partner used up their final turn.
    for k in v["own_card_knowledge"][2:]:
        k.update(plausible_colors=["G","W","B"])
    # One previously unknown playable card remains among the final three slots.
    last = dict(action_type="REVEAL_COLOR",color="R",target_offset=1)
    v["own_card_knowledge"][0].update(color="R",plausible_colors=["R"])
    v["own_card_knowledge"][1].update(color="Y",plausible_colors=["Y"])
    final = Coordination(v,[dict(move=last)])
    assert final.audit["last_chance"] and final.kind == "weigh_play"
    assert final.suggestion["card_index"] in (2,3,4)
    assert final.probs[final.suggestion["card_index"]] == pytest.approx(1/3)
    assert Coordination(dict(v,life_tokens=1),[dict(move=last)]).kind == "restore_information"
    inspect(final)


def test_activation_depends_on_visible_constraints_only():
    opening = _hanabi_opening().view.extra_visible
    proj = dict(parameters=opening, public_moves=[])
    a = evidence_for("hanabi",proj,None)
    for field in ("env_seed","partner_name","item_id","offline_truth","own_hand"):
        opening[field] = "untrusted"
    b = evidence_for("hanabi",proj,None)
    assert a.audit == b.audit and a.note == b.note
    with pytest.raises(ValueError):
        evidence_for("unregistered",proj,None)
