def selftest(policy):
    class C:
        pass

    board=[[0,1,2],[1,2,0],[2,0,1]]
    total=[1,1,1]
    view={
        "actions_elapsed":0,
        "board":board,
        "can_accept":False,
        "color_names":["A","B","C"],
        "incoming_offer_for_me":None,
        "max_actions":100,
        "opponent_initial_chips":[0,0,0],
        "own_goal":[0,0],
        "own_initial_chips":[1,0,0],
        "own_initial_utility":50,
        "people":["P0","P1"],
        "round":1,
        "rules":{"start":[1,1],"action_cost":1,"goal_bonus":500,"net_step_points":100,"unused_chip_points":50},
        "seat":"P0",
        "total_chip_pool":total
    }
    c=C()
    c.view=view
    c.space={"total_chip_pool":total,"can_accept":False}
    c.step=1
    c.history=()
    c.memory={}

    acts=policy.propose(c,5)
    assert isinstance(acts,list)
    assert 1<=len(acts)<=5
    assert any(a.get("action")=="withdraw" for a in acts)
    for a in acts:
        assert policy.check_candidate(view,a) is None

    rows=[{"action":a} for a in acts]
    chosen=policy.suggest(c,rows)
    assert any(chosen==a for a in acts)
    sub=[rows[0]]
    fb=policy.fallback(c,sub)
    assert fb==sub[0]["action"]

    for a in acts:
        p=policy.forecast(c,a)
        if a.get("action")=="propose":
            assert p is None or (0.0<=p<=1.0)
        else:
            assert p is None or (0.0<=p<=1.0)

    assert policy.check_candidate(view,{"action":"accept"}) is not None
    assert policy.check_candidate(view,{"action":"propose","offer":[2,0,0]}) is not None
    assert policy.check_candidate(view,{"action":"propose","offer":[0,1,0]}) is None
    assert policy.check_candidate(view,{"action":"propose","offer":[1,0]}) is not None
    assert policy.check_candidate(view,{"action":"bogus"}) is not None

    view2=dict(view)
    view2["can_accept"]=True
    view2["incoming_offer_for_me"]=[0,0,1]
    c2=C()
    c2.view=view2
    c2.space={"total_chip_pool":total,"can_accept":True}
    c2.step=3
    c2.history=()
    c2.memory={}
    acts2=policy.propose(c2,5)
    assert any(a.get("action")=="accept" for a in acts2)
    assert policy.check_candidate(view2,{"action":"accept"}) is None

    p2=policy.forecast(c2,{"action":"propose","offer":[0,0,0]})
    assert 0.0<=p2<=1.0
    assert policy.forecast(c2,{"action":"withdraw"}) is None
    assert policy.forecast(c2,{"action":"accept"}) is None

    acts3=policy.propose(c,1)
    assert isinstance(acts3,list) and len(acts3)<=1
    acts4=policy.propose(c,2)
    assert isinstance(acts4,list) and len(acts4)<=2

    c3=C()
    c3.view=view
    c3.space={"total_chip_pool":total,"can_accept":False}
    c3.step=1
    c3.history=()
    c3.memory={}
    assert isinstance(policy.suggest(c3,[]),dict)
