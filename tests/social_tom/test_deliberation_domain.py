"""Opt-in domain evidence uses only public movements and seat-projected information."""
from copy import deepcopy
import json

import pytest

from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.deliberation.negotiation import Negotiation
from socialrsi.agents.social_tom.deliberation.visible import CardEvidence, LagEvidence
from socialrsi.agents.social_tom.deliberation.reuse import static_comparison
from socialrsi.experiments.social_tom_prefix import SEATS
from socialrsi.workspace import ct_offers
from tests.social_tom.test_domain_variants import _hanabi_opening
from tests.social_tom.test_review_controls import fixture


def test_ignore_former_false_negative_in_comments_but_not_actual_references():
    code = b"import w\n# inferred from their behavior\np=.7 # w.c used last time\nw.branches(a, f)\n"
    assert static_comparison(code)
    assert not static_comparison(code+b"p = w.c['x']")
    assert not static_comparison(code+b"import data")
    assert not static_comparison(code+b"'")
    assert not static_comparison(code+b"(\n")
    assert not static_comparison(b"# w.branches(a, f)\n")
    assert not static_comparison(b"\xff"+code)


def test_lag_evidence_respects_role_and_uses_sequential_scoring():
    h = [dict(my_choice=x, opponent_choice=y) for x,y in ((0,1),(1,0),(0,1),(1,0))]
    v = LagEvidence(dict(round_history=h,role="seeker"))
    assert v.consensus == 1
    assert v.reason({"action":0})[0] and not v.reason({"action":1})[0]
    assert not v.reject({"action":0})
    d = v.audit["transitions"][0]
    assert d["brier"] == round((.25+.25+1/9)/3,4)
    assert d["same"] == 3 and d["transitions"] == 3
    other = LagEvidence(dict(round_history=h,role="hider"))
    assert not other.reason({"action":0})[0] and other.reason({"action":1})[0]
    assert not LagEvidence(dict(round_history=h[:3],role="hider")).consensus
    h[-1]["opponent_choice"]=1
    assert LagEvidence(dict(round_history=h,role="seeker")).consensus is None


def test_degenerate_input_not_assumed_to_be_a_lag_rule():
    h = [dict(my_choice=0, opponent_choice=1)]*12
    assert LagEvidence(dict(round_history=h,role="seeker")).consensus is None


def test_hand_evidence_marks_dead_prerequisites_without_excluding_other_suits():
    view = dict(fireworks={"R":0,"G":0}, rank_copies=[2,1], life_tokens=1, deck_size=1,
                discard_pile=[dict(color="R",rank=0)]*2, partner_hand=[dict(color="G",rank=1)],
                own_card_knowledge=[dict(plausible_colors=[c], plausible_ranks=[r])
                                    for c,r in [("R",1),("G",0)]])
    ev = CardEvidence(view)
    assert ev.audit["dead"] == [1,0] and ev.certain == [1]
    assert ev.reason(dict(action_type="PLAY", card_index=0))[0] == "impossible_play"
    assert ev.reject(dict(action_type="PLAY", card_index=0))
    assert not ev.reject(dict(action_type="PLAY", card_index=1))
    assert ev.reason(dict(action_type="DISCARD", card_index=0)) == ("", "")
    assert not ev.reject(dict(action_type="REVEAL_COLOR", color="R"))
    assert ev.reason(dict(action_type="DISCARD", card_index=1))[0] == "discard_risk"


def trade_inputs():
    view = dict(board=[[0,1,0],[1,0,1],[0,1,0]], own_goal=[0,1],
                total_chip_pool=[1,1,0,0,0], own_initial_chips=[1,0,0,0,0],
                opponent_initial_chips=[0,1,0,0,0], own_initial_utility=50,
                can_accept=False, actions_elapsed=0, max_actions=10,
                rules=dict(start=[1,1],net_step_points=100,goal_bonus=500,unused_chip_points=50,action_cost=1))
    return view


def test_trade_support_never_reads_a_hidden_goal_and_keeps_certain_net_separate():
    c = trade_inputs()
    before = deepcopy(c)
    cat = ct_offers.catalogue(c, [], "P0")
    ev = Negotiation(c, [], "P0", cat)
    assert c == before
    assert ev.meta["total"] == ev.meta["scenarios"] == 8 and ev.meta["fixed"]==-1
    for row in ev.rows.values():
        assert 0<=row["firm"]<=row["better"]<=8
        if row["threshold"] is not None:
            assert row["threshold"] == pytest.approx(1/(row["net"]+2))
    with pytest.raises(ValueError):
        Negotiation(c,[dict(player="P0")],"P0",cat)
    incoming = [0,1,0,0,0]
    c.update(can_accept=True, incoming_offer_for_me=incoming, actions_elapsed=1)
    history = [dict(action="propose",player="P1",offer_for_actor=[1,0,0,0,0])]
    quotes=ct_offers.catalogue(c,history,"P0")
    ev=Negotiation(c,history,"P0",quotes)
    assert ev.reject({"action":"withdraw"}) and not ev.reject({"action":"accept"})
    assert ev.reason({"action":"withdraw"})[0]=="lower_certain_value"


def test_domain_summary_does_not_appear_in_the_general_condition():
    for arm, show in (("SocialExec",False),("SocialExec+Domain",True)):
        _, turn, messages = fixture(arm, [1], revision=16)
        r = turn(1)
        log=r.audit["deliberation"]
        assert ("visible_checks" in log) == show
        assert ("One-step tests" in str(messages)) == show
        assert "private-name" not in str(messages) and "private-truth" not in str(messages)


@pytest.mark.parametrize("alternative,submitted,status", [(1,0,"infeasible_change"), (2,2,"accepted")])
def test_domain_check_requires_a_feasible_replacement_for_an_impossible_play(alternative, submitted, status):
    opening = _hanabi_opening()
    knowledge = opening.view.extra_visible["own_card_knowledge"]
    for slot, (color,rank) in enumerate((("R",1), ("G",1), ("R",0))):
        knowledge[slot] = dict(color=color, rank=rank, plausible_colors=[color], plausible_ranks=[rank])
    requests = []

    def scripted(model,system,messages,tools=None,**kwargs):
        requests.append(messages)
        value = dict(action_type="PLAY", card_index=0)
        if not tools:
            value.update(card_index=alternative, evidence="Guaranteed playable by visible constraints [2]")
        return dict(text=json.dumps(value), finish_reason="stop", usage=dict(input_tokens=20, output_tokens=10))

    agent = build_social_tom_agent(method_id="SocialExec+Domain", benchmark="hanabi", episode_key="test",
                                   seat_name="P0", model="offline", call_model=scripted, control_revision=16)
    result = agent.decide_turn(adapter=SEATS["hanabi"](), state=opening, seat_name="P0", turn_idx=1,
                               tag_prefix="test")
    assert len(requests) == result.budget["model_calls"] == 2
    assert result.audit["deliberation"]["review_reason"] == "impossible_play"
    assert result.audit["decision_review"]["status"] == status
    assert result.action.payload == dict(action_type="PLAY", card_index=submitted)
