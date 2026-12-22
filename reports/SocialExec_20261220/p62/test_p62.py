"""Offline checks for paired sampling, attribution and cluster-aware summaries."""
from collections import Counter
from copy import deepcopy

import pytest

from reports.SocialExec_20261220.p62 import (
    analyze, ct_candidates, ct_order, hanabi_hints, hanabi_risk, rhs_exposure, rhs_signal, run,
)


@pytest.fixture(scope="module")
def panels():
    return {b:run.schedule(b) for b in run.BATCHES}


def test_predeclared_batch_sizes_and_policies(panels):
    assert len(panels)==10 and sum(map(len,panels.values()))==96
    for b,tasks in panels.items():
        assert 2*run.BATCHES[b]==len(tasks)<=12
        assert len({t.record_key for t in tasks})==len(tasks)
        assert all(t.model==run.MODEL and t.effort=="low" and t.budget_policy.max_tokens_per_call==32768
                   and t.split in ("offline_dev","screen") for t in tasks)
        for i in range(0,len(tasks),2):
            a,s = tasks[i:i+2]
            assert a.pair_key==s.pair_key and a.budget_policy==s.budget_policy
            assert a.opening_sha256==s.opening_sha256 and a.item_payload==s.item_payload
            assert {a.arm,s.arm}=={"text_base","socialexec_domain"}
    assert run.for_arm({"extra":{"control_revision":{"A":None,"SD":17}}},"A")["extra"]["control_revision"] is None
    assert run.for_arm({"extra":{"control_revision":{"A":None,"SD":17}}},"SD")["extra"]["control_revision"]==17


def test_ct_only_repeats_the_three_planned_cases(panels):
    def keys(*names):
        return {t.pair_key for name in names for t in panels[name]}
    originals = {t.pair_key for t in run.prev.schedule("A","ct")}
    assert keys("ct_repeat_a","ct_repeat_b")==originals
    assert keys("ct_focus_1")==keys("ct_focus_2")<originals
    assert {(t.item_id,t.evaluated_seat) for t in panels["ct_focus_1"]}==run.FOCUS
    new = [t for b in ("ct_dev_a","ct_dev_b") for t in panels[b] if t.arm=="text_base"]
    assert len({t.item_id for t in new})==4 and all(t.split=="offline_dev" for t in new)
    assert Counter((t.evaluated_seat,t.other_roles) for t in new)=={
        (s,o):2 for s in ("P0","P1") for o in ("ToM0","ToM1")}


def test_rhs_seed_and_role_balance(panels):
    same,cross,fresh = [panels[b][::2] for b in ("rhs_repeat","rhs_cross","rhs_new")]
    assert {t.pair_key for t in same}=={t.pair_key for t in run.prev.schedule("A","rhs")}
    assert {t.pair_key for t in same}.isdisjoint(t.pair_key for t in cross)
    for x in same:
        assert {(t.evaluated_seat,t.other_roles) for t in same+cross if t.env_seed==x.env_seed}=={
            (r,p) for r in ("seeker","hider") for p in ("WSLS","ToM2")}
    assert {t.env_seed for t in fresh}=={t.env_seed+1000 for t in same}
    assert Counter(t.env_seed for t in fresh)=={x:2 for x in (58812,60708,52729)}
    assert all(t.repeat==1 and t.other_roles=="ToM2" and t.item_payload["env_seed"]==t.env_seed for t in fresh)


def test_hanabi_matched_partners_new_decks(panels):
    old = run.prev.schedule("A","hanabi")
    fresh = panels["hanabi_dev"][::2]
    assert len({t.item_id for t in fresh})==4
    assert {(t.evaluated_seat,t.other_roles) for t in old}=={(t.evaluated_seat,t.other_roles) for t in fresh}
    assert {t.env_seed for t in old}.isdisjoint(t.env_seed for t in fresh)


def fake(panels):
    games = []
    for batch,tasks in panels.items():
        for t in tasks:
            games.append(dict(batch=batch,game=t.benchmark,split=t.split,item=t.item_id,
                              seat=t.evaluated_seat,other=t.other_roles,seed=t.env_seed,repeat=t.repeat,
                              pair=t.pair_key,opening=t.opening_sha256,arm=run.BY_METHOD[t.arm],score=0.,
                              rhs_expected=1. if t.benchmark=="rhs" else None,
                              termination="complete",usd=0.))
    return games


@pytest.mark.parametrize("change",["lose","copy","seed","arm","open","null","nonfinite"])
def test_incomplete_or_misaligned_rejected(panels,change):
    games = fake(panels)
    if change=="lose":
        games.pop()
    elif change=="copy":
        games.append(deepcopy(games[0]))
    elif change=="seed":
        games[0]["seed"]+=1
    elif change=="arm":
        games[0]["arm"]=games[1]["arm"]
    elif change=="open":
        games[0]["opening"]="new"
    elif change=="null":
        next(r for r in games if r["game"]=="rhs")["rhs_expected"]=None
    else:
        games[0]["score"]=float("nan")
    with pytest.raises(ValueError):
        analyze.pair_rows(games,list(panels))


def test_targeted_ct_not_weighted_twice_and_two_rhs_seats_removed_together(panels):
    games = fake(panels)
    for r in games:
        if r["arm"]=="SD":
            r["score"] = 300 if r["batch"].startswith("ct_focus") else (100 if r["seed"]==58812 else -2)
    pairs = analyze.pair_rows(games,list(panels))
    partitions = dict(analyze.groups(pairs))
    assert len(pairs)==48 and len(partitions)==13
    for seat in ("hider","seeker"):
        role = partitions["rhs_all_ToM2_"+seat]
        assert len(role)==6 and all(r["seat"]==seat for r in role)
    assert analyze.summarize(partitions["rhs_balanced"])["pairs"]==12
    assert analyze.summarize(partitions["rhs_balanced"])["clusters"]==3
    assert analyze.summarize(partitions["ct_repeat"])["delta"]==-2
    assert analyze.summarize(partitions["ct_focus"])["delta"]==300
    combined = analyze.summarize(partitions["rhs_all_ToM2"])
    assert (combined["pairs"],combined["clusters"],combined["omit_min"])==(12,6,-2)
    assert combined["delta"]==15 and combined["expected_delta"]==0
    assert len(partitions["rhs_original_WSLS"])==6
    omitted = list(analyze.sensitivity([("rhs_all_ToM2",partitions["rhs_all_ToM2"])]))
    assert len(omitted)==6 and all(r["pairs"]==10 for r in omitted)
    assert all("omit_min" not in r and "omit_max" not in r for r in omitted)
    assert min(r["delta"] for r in omitted) == combined["omit_min"]


@pytest.mark.parametrize("seat,expected_follow", [("seeker",1),("hider",0)])
def test_prequential_lag_signal_does_not_use_current_reveal(seat,expected_follow):
    def replay(last):
        mine,other = [0,1,1,0,0],[1,0,1,1,last]
        detail = [dict(decision=i,action=x,opponent=y,payoff=1 if (x==y)==(seat=="seeker") else -1,
                       expected=0) for i,(x,y) in enumerate(zip(mine,other),1)]
        meta = dict(batch="rhs_new",item="sample",seat=seat,arm="A",other="ToM2",seed=1,
                    score=sum(r["payoff"] for r in detail),rhs_expected=0)
        return rhs_signal.path_summary(dict(game=meta,extra=[],detail=detail))
    match,mismatch = replay(0),replay(1)
    assert match["signal"]==mismatch["signal"]==1
    assert match["action_aligned"]==mismatch["action_aligned"]==expected_follow
    assert match["signal_correct"]==1 and mismatch["signal_correct"]==0


def test_next_price_is_selected_before_observing_reply():
    def candidate(rank,price,reply):
        return dict(group="ct_dev",item="example",seat="P0",other="ToM0",decision=1,
                    rank=rank,if_accepted=price,selected=rank==1,shown_holding=[rank],
                    nearest_higher=rank==3,supported=2,scenarios=10,
                    actual_final=40,terminal=reply!="propose",reply=reply,
                    score=price if reply=="accept" else None,revert_reply="accept",revert_score=38)
    options = [candidate(1,40,"accept"),candidate(2,140,"accept"),
               candidate(4,90,"accept"),candidate(3,90,"propose")]
    r, = ct_candidates.next_price(options)
    assert r["rank"]==3 and r["local_delta"] is None and r["delta_with_reversion"]==-2
    options[0]["selected"]=False
    assert list(ct_candidates.next_price(options))==[]


def test_policy_fingerprint_sensitive_only_to_policy():
    path = "src/socialrsi/agents/social_tom/deliberation/horizon.py"
    m = {"hashes":{path:"original","inference.py":"unrelated"}}
    ref = run.policy_digest(m)
    m["hashes"]["inference.py"]="new"
    assert run.policy_digest(m)==ref
    m["hashes"][path]="different"
    assert run.policy_digest(m)!=ref


def test_same_ct_allocation_after_a_counter_is_separate_from_a_direct_deal():
    assert ct_order.next_higher([{"net":n} for n in (100, 250, 150, 150, 50)]) == 2
    assert ct_order.next_higher([{"net":n} for n in (100, 100, 50)]) is None
    first = ["propose", "propose", "withdraw"]
    assert ct_order.classify(first, ["propose", "propose", "accept"]) == "matched_counter"
    assert ct_order.classify(first, ["propose", "propose", "propose", "withdraw"]) == "withdraw"
    deal = ["propose", "accept"]
    assert ct_order.classify(deal, deal) == "not_reached"
    with pytest.raises(ValueError):
        ct_order.classify(first, deal)


def test_rhs_window_counts_are_based_on_fresh_trajectories():
    # One draft per game conflicts with a predictable opponent and gets corrected on the last round.
    steps = []
    for _ in range(6):
        public = [i%2 for i in range(50)]
        opponent = [1]+public[:-1]
        from socialrsi.agents.social_tom.deliberation.consequences import Exposure
        history = []
        evidence,detail = [],[]
        for i,(mine,theirs) in enumerate(zip(public,opponent),1):
            check = Exposure(dict(role="hider",round_history=history))
            evidence.append(dict(decision=i,predicted=check.consensus,actual=theirs,final=mine,
                                 draft=mine if i<50 else theirs))
            detail.append(dict(decision=i,action=mine,opponent=theirs,payoff=1,expected=1))
            history.append(dict(my_choice=mine,opponent_choice=theirs))
        meta = dict(batch="rhs_cross",item="sample",seat="hider",arm="SD",other="WSLS",seed=1,
                    score=50,rhs_expected=50)
        rhs_signal.path_summary(dict(game=meta,extra=evidence,detail=detail),steps)
    windows = list(rhs_signal.windows(steps))
    assert len(windows)==5 and all(w["final_conflict"]==0 for w in windows)
    assert [w["draft_conflict"] for w in windows]==[0,0,0,0,6]
    with pytest.raises(ValueError):
        list(rhs_signal.windows(steps[:-1]))


def test_equally_weight_unchosen_hints_and_omit_only_without_a_comparison():
    def branch(hint, points, chosen=False):
        return dict(hint=hint, chosen=chosen, points=points, new_slots="0" if chosen else "",
                    used_new=bool(chosen and points))
    actual = branch("R", 1, True)
    better = hanabi_hints.compare([actual, branch("0", 0), branch("1", 1)])
    assert better["advantage"] == 0.5 and better["other_mean"] == 0.5 and better["new"]
    assert better["worse_exists"] and not better["better_exists"]
    assert hanabi_hints.compare([actual])["advantage"] is None
    assert not hanabi_hints.compare([branch("G", None, True), branch("B", None)])["eligible"]
    for alternative in (branch("W", None), branch("R", 0), branch("Y", 0, True)):
        with pytest.raises(ValueError):
            hanabi_hints.compare([actual, alternative])


def test_only_successful_play_at_the_newly_revealed_slot_counts():
    move = {"action_type":"REVEAL_RANK", "rank":1}
    def reply(slot, points):
        result = dict(reply={"move":{"action_type":"PLAY", "card_index":slot}}, partner_points=points)
        return hanabi_hints.result(move, [1, 3], result, False)
    assert reply(1, 1)["used_new"] and not reply(2, 1)["used_new"] and not reply(1, 0)["used_new"]
    last = hanabi_hints.result(move, [1, 3], dict(reply=None, partner_points=None), True)
    assert last["points"] is None and not last["used_new"]


def test_opportunity_excludes_already_known_and_unavailable_plays():
    evidence = dict(partner_playable=[], partner_clue_playable=[], hints=[])
    assert hanabi_hints.opportunity(evidence, 0) == "none_playable"
    evidence.update(partner_playable=[0], partner_clue_playable=[0])
    assert hanabi_hints.opportunity(evidence, 1) == "already_known"
    evidence.update(partner_playable=[0, 1])
    assert hanabi_hints.opportunity(evidence, 0) == "no_token"
    evidence.update(hints=[{"new_playable":[]}])
    assert hanabi_hints.opportunity(evidence, 2) == "no_single_clue"
    evidence["hints"].append({"new_playable":[1]})
    assert hanabi_hints.opportunity(evidence, 2) == "available"


def test_possible_clue_content_uses_only_distinct_visible_values():
    hand = [dict(color="R",rank=0), dict(color="R",rank=2), dict(color="W",rank=2)]
    clues = list(hanabi_hints.possible_clues(hand))
    assert len(clues) == 4 and all(x["target_offset"] == 1 for x in clues)
    assert {hanabi_hints.label(x) for x in clues} == {"R", "W", "0", "2"}


def test_card_opportunity_is_not_duplicated_when_the_slot_moves():
    case = dict(panel="trial", arm="A", item="d0", seat="P1", partner="sample")
    a = dict(**case, decision=5, tokens=0, potential_slots=[1], taken_slots=[])
    b = dict(**case, decision=6, tokens=1, potential_slots=[0], taken_slots=[0])
    hanabi_hints.attach_ids(a, ["c3", "c6"])
    hanabi_hints.attach_ids(b, ["c6", "c8"])
    result, = hanabi_hints.cards([a,b])
    assert (result["card"], result["chances"], result["legal"], result["first_chosen"]) == ("c6", 2, 1, 6)


def test_lost_copy_does_not_block_the_same_future_points_twice():
    view = dict(discard_pile=[dict(color="Y",rank=1)], fireworks={"Y":1,"R":2})
    assert hanabi_risk.ceiling(view, [3,2,2,2,1]) == 10
    view["discard_pile"] += [dict(color="Y",rank=1)]
    assert hanabi_risk.ceiling(view, [3,2,2,2,1]) == 6
    view["discard_pile"] += [dict(color="Y",rank=4),dict(color="R",rank=0)]*3
    assert hanabi_risk.ceiling(view, [3,2,2,2,1]) == 6


def test_lowest_loss_discard_must_be_legal_and_breaks_ties_by_slot():
    view = dict(legal_moves=[dict(action_type="PLAY",card_index=1)])
    assert hanabi_risk.lowest_discard(view, [0.8,0.,0.1,0.1]) is None
    view["legal_moves"] += [dict(action_type="DISCARD", card_index=i) for i in (3,2,0)]
    assert hanabi_risk.lowest_discard(view, [0.8,0.,0.1,0.1]) == 2


def test_majority_is_updated_after_the_reveal_only():
    m = rhs_exposure.Majority()
    assert m.predict() is None and m.public_alternative() is None
    m.reveal(0, 1, -1)
    assert m.predict() is None and m.net == 0
    m.reveal(0, 1, -1)
    assert m.predict() == 0 and m.public_alternative() is None
    m.reveal(0, 1, -1)
    assert m.net == -1 and m.public_alternative() == 1
    m.reveal(1, 1, 1)
    assert m.net == -2 and m.public_alternative() is None


def test_exposure_suggestion_is_independent_of_hidden_probabilities():
    def score(q):
        g = dict(batch="test", arm="A", item="case", seed=1, seat="seeker", other="hidden",
                 score=-50, rhs_expected=50*q)
        steps = [dict(decision=i, action=0, opponent=1, payoff=-1, expected=q) for i in range(1, 51)]
        return rhs_exposure.inspect(g, steps, None)
    a, b = score(-0.75), score(0.5)
    assert a["majority_observed"] == b["majority_observed"] == -48
    assert a["raw_changes"] == b["raw_changes"] == 47
    assert a["raw_changes_observed"] == b["raw_changes_observed"] == 94
    assert a["raw_changes_expected"] > 0 > b["raw_changes_expected"]
