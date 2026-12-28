def selftest(policy):
    class C:
        pass

    def unknown():
        return {
            'color': None,
            'rank': None,
            'plausible_colors': ['R', 'Y', 'G', 'W', 'B'],
            'plausible_ranks': [0, 1, 2, 3, 4],
        }

    def make(own, partner, fw, tokens=8, lives=3, rows=None):
        c = C()
        c.history = []
        c.space = {}
        c.view = {
            'deck_size': 40,
            'discard_pile': [],
            'fireworks': fw,
            'information_tokens': tokens,
            'legal_moves': [],
            'life_tokens': lives,
            'own_card_knowledge': own,
            'partner_card_knowledge': [unknown() for _ in range(5)],
            'partner_hand': partner,
            'people': ['P0', 'P1'],
            'rank_copies': [3, 2, 2, 2, 1],
            'round': 1,
            'seat': 'P0',
        }
        if rows is None:
            rows = []
        c.view['legal_moves'] = [r['action'] for r in rows]
        return c, rows

    fw = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}

    own = [unknown() for _ in range(5)]
    own[0] = {
        'color': 'R',
        'rank': 0,
        'plausible_colors': ['R'],
        'plausible_ranks': [0],
    }
    partner = [{'color': 'Y', 'rank': 1} for _ in range(5)]
    rows = [
        {'action': {'action_type': 'PLAY', 'card_index': 0}},
        {'action': {'action_type': 'DISCARD', 'card_index': 0}},
        {'action': {'action_type': 'REVEAL_COLOR', 'color': 'Y', 'target_offset': 1}},
    ]
    c, rows = make(own, partner, fw, tokens=7, rows=rows)
    assert policy.suggest(c, rows) == rows[0]['action']

    own = [unknown() for _ in range(5)]
    partner = [{'color': 'R', 'rank': 0}] + [{'color': 'Y', 'rank': 1} for _ in range(4)]
    rows = [
        {'action': {'action_type': 'PLAY', 'card_index': 0}},
        {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}},
        {'action': {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}},
    ]
    c, rows = make(own, partner, fw, tokens=8, rows=rows)
    r = policy.suggest(c, rows)
    assert r['action_type'] in ('REVEAL_COLOR', 'REVEAL_RANK')

    rows = [
        {'action': {'action_type': 'PLAY', 'card_index': 0}},
        {'action': {'action_type': 'DISCARD', 'card_index': 0}},
    ]
    c, rows = make(own, partner, fw, tokens=0, rows=rows)
    r = policy.suggest(c, rows)
    assert r in c.view['legal_moves']

    rows = [
        {'action': {'action_type': 'PLAY', 'card_index': 0}},
        {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}},
    ]
    c, rows = make(own, partner, fw, tokens=8, rows=rows)
    r = policy.suggest(c, rows)
    assert r in c.view['legal_moves']

    assert policy.suggest(c, []) is None
