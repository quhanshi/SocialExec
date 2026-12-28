def selftest(policy):
    def unk():
        return {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}

    def make_view(**kw):
        v = {
            'deck_size': 40,
            'discard_pile': [],
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 8,
            'life_tokens': 3,
            'own_card_knowledge': [unk() for _ in range(5)],
            'partner_card_knowledge': [unk() for _ in range(5)],
            'partner_hand': [],
            'legal_moves': [],
        }
        v.update(kw)
        return v

    class C:
        pass

    def ctx(v):
        c = C()
        c.view = v
        c.space = v.get('legal_moves', [])
        c.history = []
        c.memory = {}
        return c

    def rows(*actions):
        return [{'action': a} for a in actions]

    v = make_view()
    v['own_card_knowledge'][0] = {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
    r = rows({'action_type': 'DISCARD', 'card_index': 0}, {'action_type': 'PLAY', 'card_index': 0})
    a = policy.suggest(ctx(v), r)
    assert a['action_type'] == 'PLAY' and a['card_index'] == 0

    v = make_view(fireworks={'R': 5, 'Y': 5, 'G': 5, 'W': 5, 'B': 5}, information_tokens=8)
    v['own_card_knowledge'][0] = {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
    v['partner_hand'] = []
    v['partner_card_knowledge'] = []
    r = rows({'action_type': 'PLAY', 'card_index': 0})
    a = policy.suggest(ctx(v), r)
    assert a['action_type'] == 'PLAY' and a['card_index'] == 0

    v = make_view()
    v['partner_hand'] = [{'color': 'G', 'rank': 0}]
    v['partner_card_knowledge'] = [unk()]
    r = rows({'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1})
    a = policy.suggest(ctx(v), r)
    assert a['action_type'] == 'REVEAL_RANK' and a['rank'] == 0

    v = make_view(fireworks={'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, information_tokens=2)
    v['own_card_knowledge'][0] = {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
    v['partner_hand'] = []
    v['partner_card_knowledge'] = []
    r = rows({'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'DISCARD', 'card_index': 0})
    a = policy.suggest(ctx(v), r)
    assert a['action_type'] == 'DISCARD' and a['card_index'] == 0

    v = make_view(deck_size=0, life_tokens=2, information_tokens=2)
    v['own_card_knowledge'][0] = {'color': 'R', 'rank': None, 'plausible_colors': ['R'], 'plausible_ranks': [0, 1]}
    v['partner_hand'] = []
    v['partner_card_knowledge'] = []
    r = rows({'action_type': 'DISCARD', 'card_index': 0}, {'action_type': 'PLAY', 'card_index': 0})
    a = policy.suggest(ctx(v), r)
    assert a['action_type'] == 'PLAY' and a['card_index'] == 0
