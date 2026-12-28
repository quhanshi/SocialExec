def selftest(policy):
    class C:
        pass

    def base_view(own, partner_hand=None, partner_know=None, fw=None, life=3):
        return {
            'fireworks': fw or {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'own_card_knowledge': own,
            'partner_hand': partner_hand or [],
            'partner_card_knowledge': partner_know or [],
            'life_tokens': life,
            'information_tokens': 8,
            'deck_size': 40,
            'discard_pile': [],
            'legal_moves': []
        }

    def run(view, legal):
        c = C()
        c.view = view
        c.space = legal
        c.history = []
        c.memory = {}
        view['legal_moves'] = legal
        rows = [{'action': a} for a in legal]
        return policy.suggest(c, rows)

    fw0 = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
    unknown = {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}

    own = [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}]
    legal = [{'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'DISCARD', 'card_index': 0}]
    assert run(base_view(own, [{'color': 'Y', 'rank': 1}], [{}], fw0), legal) == legal[0]

    own2 = [dict(unknown)]
    legal2 = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
        {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}
    ]
    partner_know = [{'color': None, 'rank': 0, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0]}]
    a = run(base_view(own2, [{'color': 'R', 'rank': 0}], partner_know, fw0), legal2)
    assert a['action_type'] == 'REVEAL_COLOR'

    own3 = [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}]
    fw3 = {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
    legal3 = [{'action_type': 'DISCARD', 'card_index': 0}]
    assert run(base_view(own3, [], [], fw3), legal3)['action_type'] == 'DISCARD'

    own4 = [dict(unknown)]
    legal4 = [{'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'DISCARD', 'card_index': 0}]
    assert run(base_view(own4, [], [], fw0, life=1), legal4)['action_type'] == 'DISCARD'

    assert run(base_view([], [], [], fw0), []) is None

    legal6 = [
        {'action_type': 'REVEAL_RANK', 'rank': 1, 'target_offset': 1},
        {'action_type': 'REVEAL_COLOR', 'color': 'Y', 'target_offset': 1}
    ]
    a6 = run(base_view(own4, [{'color': 'Y', 'rank': 1}, {'color': 'R', 'rank': 2}], [{}, {}], fw0, life=1), legal6)
    assert a6['action_type'] in ('REVEAL_RANK', 'REVEAL_COLOR')
