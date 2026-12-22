"""R17's second-offer, opportunity and predictability estimates on synthetic observations."""
from copy import deepcopy
import json
import re

import pytest

from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.experiments.social_tom_prefix import SEATS
from tests.social_tom.test_domain_variants import _hanabi_opening
from socialrsi.agents.social_tom.deliberation.consequences import Exposure, PlayHorizon, sequential_scores
from socialrsi.agents.social_tom.deliberation.horizon import (
    BargainingHorizon, persistence, second_offer,
)
from socialrsi.workspace import ct_offers
from tests.social_tom.test_deliberation_domain import trade_inputs
from tests.social_tom.test_review_controls import fixture


def test_first_and_fallback_do_not_double_count_any_goals():
    meta = dict(decline=-2, fixed=-1, scenarios=4)
    first = dict(holding=[3], net=100, better=2, countered=0)
    second = dict(holding=[2], net=70, better=3, countered=0)
    masks = {(3,):0b0011, (2,):0b1101}
    plan, = second_offer([first,second], masks, meta, 1)
    # Only the two residual goals can take the fallback. Each pays two extra fees.
    assert plan["one"] == 49 and plan["two"] == 84 and plan["extra"] == 2
    assert plan["backup_net"] == 68 and plan["need_counter"] == pytest.approx(3/35,abs=.0001)
    assert not second_offer([first,dict(second, countered=1)], masks, meta, 1)
    assert not second_offer([first,second], masks, dict(meta,fixed=99), 1)
    assert not second_offer([first,dict(second,better=1)], {(3,):3,(2,):1}, meta, 1)


def test_repeated_other_demand_removes_pressure_to_reverse_closure():
    view = trade_inputs()
    view.update(actions_elapsed=3, can_accept=True, incoming_offer_for_me=[0,1,0,0,0])
    ask = dict(player="P1", action="propose", offer_for_actor=[1,0,0,0,0])
    sent = dict(player="P0", action="propose", offer_for_actor=[1,1,0,0,0])
    moves = [ask,sent,deepcopy(ask)]
    ev = BargainingHorizon(view,moves,"P0",ct_offers.catalogue(view,moves,"P0"))
    assert persistence([], "P0") == 0
    assert ev.repeat == 2 and ev.audit["plans"] == []
    assert "same demand 2 times" in ev.note
    assert ev.reason(dict(action="accept")) == ("","")
    assert ev.reason(dict(action="withdraw"))[0] == "lower_certain_value"
    assert ev.reason(dict(action="propose", offer=[1,1,0,0,0]))[0] == "unmoved_demand"
    moves[-1]["offer_for_actor"] = [0,1,0,0,0]
    assert persistence(moves,"P0") == 1


def test_opening_plan_requires_time_for_a_reply_to_the_second_offer():
    view=trade_inputs()
    view["max_actions"] = 3
    calculation = BargainingHorizon(view, [], "P0", ct_offers.catalogue(view, [], "P0"))
    assert calculation.audit["plans"] == []


def test_forecast_scored_on_the_next_revealed_transition():
    h = [dict(my_choice=x, opponent_choice=y) for x,y in [(0,0),(0,0),(1,0)]]
    assert sequential_scores([], "my_choice") is None
    assert sequential_scores(h, "my_choice") == round((.25 + 4/9)/2, 4)
    assert sequential_scores(h,"opponent_choice") == round((.25 + 1/9)/2,4)
    test=Exposure(dict(round_history=h,role="seeker"))
    assert test.audit["own_brier"] > test.audit["opponent_brier"]
    assert not test.reject(dict(action=1))


def test_critical_prerequisite_loss_is_distinct_from_play_failure():
    c = dict(fireworks={"R":0,"G":1}, rank_copies=[2,1], life_tokens=2, deck_size=1,
             discard_pile=[dict(color="R",rank=0)], partner_hand=[dict(color="G",rank=1)],
             own_card_knowledge=[dict(plausible_colors=[c], plausible_ranks=[r])
                                 for c,r in [("R",0),("G",0)]])
    ev=PlayHorizon(c)
    assert ev.audit["lost_if_discard"] == [2,0] and ev.audit["lost_by_play_error"] == [0,0]
    assert ev.audit["partner_at_risk"] == {"0":1}
    assert ev.reason(dict(action_type="DISCARD",card_index=0))[0] == "discard_risk"


def test_safe_discard_opportunity_is_only_a_review_signal():
    c = dict(fireworks={"R":0,"G":1}, rank_copies=[2,1], life_tokens=2, deck_size=1,
             discard_pile=[dict(color="R",rank=0)], partner_hand=[dict(color="G",rank=1)],
             own_card_knowledge=[dict(plausible_colors=["R"],plausible_ranks=[0,1]),
                                 dict(plausible_colors=["G"],plausible_ranks=[0])])
    ev = PlayHorizon(c)
    assert ev.audit["lost_if_discard"] == [1.5,0]
    assert ev.audit["lost_by_play_error"] == [.5,0]
    assert ev.reason(dict(action_type="DISCARD",card_index=0))[0] == "discard_risk"
    assert not ev.reject(dict(action_type="DISCARD",card_index=0))
    mixed = PlayHorizon(dict(c, rank_copies=[3,1], deck_size=3))
    assert mixed.reason(dict(action_type="DISCARD", card_index=0))[0] == "discard_alternative"
    c["deck_size"] = 0
    c["own_card_knowledge"][0]["plausible_ranks"] = [1]
    c["discard_pile"] = [dict(color="R",rank=0)]*2
    end = PlayHorizon(c)
    assert end.reason(dict(action_type="DISCARD",card_index=0)) == ("","")
    assert end.excluded_text in end.note and end.excluded_text in end.reason(dict(action_type="PLAY",card_index=0))[1]


def test_r17_has_separate_explicit_domain_treatment():
    for arm in ("A","SocialExec","DomainTools"):
        with pytest.raises(ValueError):
            fixture(arm,[0],revision=17)
    _, play, received = fixture("SocialExec+Domain",[0,0,0],revision=17)
    play(1)
    play(2)
    assert "predicting your bit" not in str(received[-1])
    result=play(3)
    assert "predicting your bit" in str(received[-1])
    assert "private-name" not in str(received) and "private-truth" not in str(received)
    assert result.audit["deliberation"]["revision"] == 17


def test_excluded_index_is_citable_from_the_original_input():
    opening = _hanabi_opening()
    knowledge = opening.view.extra_visible["own_card_knowledge"]
    for slot, rank in enumerate((1,0)):
        knowledge[slot] = dict(color="R",rank=rank,plausible_colors=["R"],plausible_ranks=[rank])
    source = []

    def scripted(model,system,messages,tools=None,**kwargs):
        if tools:
            source.append(messages[0]["content"])
            value = dict(action_type="PLAY",card_index=0)
        else:
            quote = re.search(r'earlier excerpt as the evidence string: "([^"]+)"', messages[-1]["content"])[1]
            assert quote in source[0] and "[0]" in quote
            value = dict(action_type="PLAY",card_index=1,evidence=quote)
        return dict(text=json.dumps(value), finish_reason="stop", usage=dict(input_tokens=20,output_tokens=10))

    agent = build_social_tom_agent(method_id="SocialExec+Domain", benchmark="hanabi", episode_key="test",
                                   seat_name="P0", model="offline", call_model=scripted, control_revision=17)
    result = agent.decide_turn(adapter=SEATS["hanabi"](), state=opening, seat_name="P0", turn_idx=1,
                               tag_prefix="test")
    assert result.audit["decision_review"]["status"] == "accepted"
    assert result.action.payload == dict(action_type="PLAY", card_index=1)
