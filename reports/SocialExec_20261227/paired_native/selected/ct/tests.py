def selftest(policy):
    class C:
        pass
    view = {
        'actions_elapsed': 0,
        'board': [[3,1,4,4,0],[4,3,3,1,0],[3,3,0,4,2],[3,4,1,3,3],[0,3,3,1,0]],
        'can_accept': False,
        'color_names': ['White','Black','Magenta','Gray','Yellow'],
        'incoming_offer_for_me': None,
        'max_actions': 100,
        'opponent_initial_chips': [0,0,1,2,1],
        'own_goal': [3,0],
        'own_initial_chips': [1,1,0,0,2],
        'own_initial_utility': 300,
        'people': ['P0','P1'],
        'round': 1,
        'rules': {
            'action_cost': 1,
            'goal_bonus': 500,
            'net_step_points': 100,
            'no_deal_keeps_initial': True,
            'offer_resolution_order': ['initial_withdraw','incoming_accept','counter'],
            'orthogonal_moves_only': True,
            'pay_entered_color': True,
            'start': [2,2],
            'unused_chip_points': 50
        },
        'seat': 'P0',
        'total_chip_pool': [1,1,1,2,3]
    }
    c = C()
    c.view = view
    c.space = {'total_chip_pool': view['total_chip_pool'], 'can_accept': False}
    c.history = []
    c.step = 0
    actions = policy.propose(c, 32)
    assert isinstance(actions, list)
    assert 1 <= len(actions) <= 32
    seen = set()
    for act in actions:
        assert isinstance(act, dict)
        a = act.get('action')
        assert a in ('propose', 'accept', 'withdraw')
        key = str(sorted(act.items()))
        assert key not in seen
        seen.add(key)
        if a == 'propose':
            offer = act.get('offer')
            assert isinstance(offer, list) and len(offer) == 5
            for i, x in enumerate(offer):
                assert isinstance(x, int)
                assert 0 <= x <= view['total_chip_pool'][i]
        if a == 'accept':
            assert view['can_accept'] is True
    rows = [{'action': actions[0]}]
    chosen = policy.suggest(c, rows)
    assert chosen == actions[0]
    view2 = dict(view)
    view2['can_accept'] = True
    view2['incoming_offer_for_me'] = [1,1,1,1,2]
    c2 = C()
    c2.view = view2
    c2.space = {'total_chip_pool': view2['total_chip_pool'], 'can_accept': True}
    c2.history = []
    c2.step = 1
    acts2 = policy.propose(c2, 32)
    assert isinstance(acts2, list) and len(acts2) >= 1
    assert acts2[0].get('action') == 'accept'
    view3 = dict(view)
    view3['can_accept'] = True
    view3['incoming_offer_for_me'] = [0,0,0,0,0]
    c3 = C()
    c3.view = view3
    c3.space = {'total_chip_pool': view3['total_chip_pool'], 'can_accept': True}
    c3.history = []
    c3.step = 2
    acts3 = policy.propose(c3, 32)
    assert isinstance(acts3, list) and len(acts3) >= 1
    assert acts3[0].get('action') != 'accept'
    assert all(a.get('action') != 'accept' for a in actions)
    row = [{'action': {'action': 'withdraw'}}]
    assert policy.fallback(c, row) == {'action': 'withdraw'}
