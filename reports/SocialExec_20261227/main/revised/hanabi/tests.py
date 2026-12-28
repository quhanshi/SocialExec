def selftest(policy):
    class C:
        pass

    def mk(actions, view):
        c = C()
        c.view = view
        c.space = actions
        c.history = []
        c.memory = {}
        rows = [{'action': a} for a in actions]
        view['legal_moves'] = actions
        return c, rows

    base_k = {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
    view = {
        'deck_size': 40,
        'discard_pile': [],
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'information_tokens': 8,
        'life_tokens': 3,
        'own_card_knowledge': [dict(base_k), dict(base_k)],
        'partner_card_knowledge': [dict(base_k)],
        'partner_hand': [{'color': 'R', 'rank': 0}],
        'rank_copies': [3, 2, 2, 2, 1],
        'seat': 'P0',
        'round': 1,
        'people': ['P0', 'P1']
    }
    view['own_card_knowledge'][0] = {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
    actions = [{'action_type': 'PLAY', 'card_index': 0}]
    c, rows = mk(actions, view)
    a = policy.suggest(c, rows)
    assert a == actions[0]

    view2 = dict(view)
    view2['own_card_knowledge'] = [
        {'color': None, 'rank': 0, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [0]},
        dict(base_k)
    ]
    actions2 = [{'action_type': 'PLAY', 'card_index': 0}]
    c2, rows2 = mk(actions2, view2)
    assert policy.suggest(c2, rows2) == actions2[0]

    view3 = dict(view)
    view3['fireworks'] = {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
    view3['own_card_knowledge'] = [
        {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]},
        dict(base_k)
    ]
    view3['information_tokens'] = 7
    actions3 = [{'action_type': 'DISCARD', 'card_index': 0}, {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}]
    c3, rows3 = mk(actions3, view3)
    assert policy.suggest(c3, rows3) == actions3[0]

    view4 = dict(view)
    view4['information_tokens'] = 7
    view4['partner_card_knowledge'] = [
        {'color': 'R', 'rank': None, 'plausible_colors': ['R'], 'plausible_ranks': [0, 1, 2, 3, 4]}
    ]
    actions4 = [{'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}]
    c4, rows4 = mk(actions4, view4)
    assert policy.suggest(c4, rows4) == actions4[0]

    actions5 = [{'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}]
    c5, rows5 = mk(actions5, view)
    c5.view['own_card_knowledge'][0] = dict(base_k)
    c5.view['information_tokens'] = 7
    c5.view['life_tokens'] = 1
    c5.view['partner_card_knowledge'] = [dict(base_k)]
    a5 = policy.suggest(c5, rows5)
    assert a5 in actions5

    c6, rows6 = mk([], view)
    assert policy.suggest(c6, rows6) is None

    c7 = C()
    c7.view = view
    assert policy.fallback(c7, [{'action': actions[0]}]) == actions[0]
    assert policy.fallback(c7, []) is None
