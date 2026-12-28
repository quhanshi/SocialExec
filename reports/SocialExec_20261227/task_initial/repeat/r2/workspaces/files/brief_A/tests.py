def selftest(policy):
    class Dummy:
        pass

    def mk(moves, view):
        c = Dummy()
        c.view = view
        c.space = moves
        c.history = []
        rows = [{'action': m} for m in moves]
        return c, rows

    moves = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 1},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}
    ]
    view = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'information_tokens': 8,
        'legal_moves': moves,
        'own_card_knowledge': [
            {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]},
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        ],
        'partner_hand': [{'color': 'Y', 'rank': 1}],
        'partner_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['Y'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        ]
    }
    c, rows = mk(moves, view)
    assert policy.suggest(c, rows) == moves[0]

    moves2 = [
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}
    ]
    view2 = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'information_tokens': 8,
        'legal_moves': moves2,
        'own_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        ],
        'partner_hand': [{'color': 'R', 'rank': 0}],
        'partner_card_knowledge': [
            {'color': 'R', 'rank': None, 'plausible_colors': ['R'], 'plausible_ranks': [0, 1]}
        ]
    }
    c2, rows2 = mk(moves2, view2)
    assert policy.suggest(c2, rows2) == moves2[1]

    moves3 = [{'action_type': 'PLAY', 'card_index': 0}]
    view3 = {
        'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
        'information_tokens': 8,
        'legal_moves': moves3,
        'own_card_knowledge': [
            {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        ],
        'partner_hand': [],
        'partner_card_knowledge': []
    }
    c3, rows3 = mk(moves3, view3)
    assert policy.suggest(c3, rows3) == moves3[0]
