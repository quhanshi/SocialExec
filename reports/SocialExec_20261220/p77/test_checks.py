"""Independent checks for the narrow changes and repeat protocol. No model or guest invocation."""
import pytest

from reports.SocialExec_20261220.p77.evaluate import check_change, could_lose_last_copy, qualifies
from reports.SocialExec_20261220.p78 import study


def knowledge(colors,ranks):
    return dict(plausible_colors=colors,plausible_ranks=ranks)


def test_joint_assignment_rules_out_a_last_copy():
    c=dict(fireworks={"A":0,"B":0},rank_copies=[1],partner_hand=[],discard_pile=[],deck_size=0,
           own_card_knowledge=[knowledge(["A","B"],[0]),knowledge(["A"],[0])])
    assert could_lose_last_copy(c,0)
    c["rank_copies"]=[2]
    c["discard_pile"]=[dict(color="A",rank=0)]
    c["deck_size"]=1
    assert not could_lose_last_copy(c,0)
    assert could_lose_last_copy(c,1)


def test_visible_partner_copy_and_blocked_ladder():
    c=dict(fireworks={"G":0},rank_copies=[2],partner_hand=[dict(color="G",rank=0)],discard_pile=[],
           deck_size=0,own_card_knowledge=[knowledge(["G"],[0])])
    assert not could_lose_last_copy(c,0)
    c.update(rank_copies=[1,1],partner_hand=[],discard_pile=[dict(color="G",rank=0)],
             own_card_knowledge=[knowledge(["G"],[1])])
    assert not could_lose_last_copy(c,0)


def test_no_arbitrary_price_changes_or_first_offer_edits():
    view={"seat":"P0"}
    old={"action":"propose","offer":[0,1,1,0,1]}
    new={"action":"propose","offer":[0,2,1,0,1]}
    past=[dict(player="P1",action="propose")]
    assert check_change("ct",view,past,old,new)==dict(chip=1)
    with pytest.raises(ValueError):
        check_change("ct",view,[],old,new)
    with pytest.raises(ValueError):
        check_change("ct",view,past,old,{**new,"offer":[0,2,1,1,1]})
    with pytest.raises(ValueError):
        check_change("ct",view,past,old,{"action":"accept"})


def test_both_batches_required_and_tie_is_insufficient():
    a=dict(batch="added",invalid=0,delta=0)
    b=dict(a,batch="original")
    assert not qualifies([a,b])
    assert qualifies([a,dict(b,delta=1)])
    assert not qualifies([dict(a,delta=-1),dict(b,delta=10)])


def test_rotation_keeps_every_history_once():
    stats={"b":[1,0],"a":[0,0],"c":[3,4],"d":[5,5]}
    result=study.rotate(stats)
    assert all(result[k]!=v for k,v in stats.items())
    assert sorted(stats.values())==sorted(result.values())
    assert result["a"]==stats["b"] and result["d"]==stats["a"]


def test_replication_is_disjoint_and_copied_policies_are_immutable():
    tasks=study.conditions()
    assert len(tasks)==24 and {r["repeat"] for r in tasks}=={6,7,8,9}
    templates=study.templates()
    assert len({x.sha256 for x in templates.values()})==4
    assert set(templates)==set(study.ARMS)
