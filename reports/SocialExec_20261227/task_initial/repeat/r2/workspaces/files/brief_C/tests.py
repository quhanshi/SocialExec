def selftest(policy):
    def mk(legal, view):
        view['legal_moves'] = legal
        rows = [{'action': a} for a in legal]
        c = type('C', (), {'view': view, 'history': [], 'space': legal})()
        return c, rows

    legal = [{'action_type': 'PLAY', 'card_index': 0},
             {'action_type': 'DISCARD', 'card_index': 1}]
    view = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'life_tokens': 3,
        'information_tokens': 8,
        'own_card_knowledge': [
            {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]},
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [1, 2]}
        ],
        'partner_hand': [],
        'partner_card_knowledge': []
    }
    c, rows = mk(legal, view)
    assert policy.suggest(c, rows) == legal[0]

    legal = [{'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
             {'action_type': 'DISCARD', 'card_index': 0}]
    view = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'life_tokens': 3,
        'information_tokens': 8,
        'own_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [0, 1]}
        ],
        'partner_hand': [{'color': 'R', 'rank': 0}],
        'partner_card_knowledge': [
            {'color': None, 'rank': 0, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [0]}
        ]
    }
    c, rows = mk(legal, view)
    assert policy.suggest(c, rows) == legal[0]

    legal = [{'action_type': 'DISCARD', 'card_index': 0},
             {'action_type': 'PLAY', 'card_index': 0}]
    view = {
        'fireworks': {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'life_tokens': 3,
        'information_tokens': 8,
        'own_card_knowledge': [
            {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
        ],
        'partner_hand': [],
        'partner_card_knowledge': []
    }
    c, rows = mk(legal, view)
    assert policy.suggest(c, rows) == legal[0]

    legal = [{'action_type': 'PLAY', 'card_index': 0}]
    view = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'life_tokens': 1,
        'information_tokens': 8,
        'own_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [0, 1]}
        ],
        'partner_hand': [],
        'partner_card_knowledge': []
    }
    c, rows = mk(legal, view)
    assert policy.suggest(c, rows) == legal[0]

    legal = [{'action_type': 'REVEAL_RANK', 'rank': 1, 'target_offset': 1}]
    view = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'life_tokens': 3,
        'information_tokens': 8,
        'own_card_knowledge': [],
        'partner_hand': [{'color': 'R', 'rank': 1}],
        'partner_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y'], 'plausible_ranks': [1, 2]}
        ]
    }
    c, rows = mk(legal, view)
    assert policy.suggest(c, rows) == legal[0]
