def selftest(policy):
    class C:
        def __init__(self, view):
            self.view = view
            self.space = view.get('legal_moves', [])
            self.history = []

    def unknown_k():
        return {
            'color': None,
            'rank': None,
            'plausible_colors': ['R','Y','G','W','B'],
            'plausible_ranks': [0,1,2,3,4]
        }

    def make_view(**kw):
        v = {
            'deck_size': 40,
            'discard_pile': [],
            'fireworks': {'R':0,'Y':0,'G':0,'W':0,'B':0},
            'information_tokens': 8,
            'legal_moves': [],
            'life_tokens': 3,
            'own_card_knowledge': [unknown_k() for _ in range(5)],
            'partner_card_knowledge': [unknown_k() for _ in range(5)],
            'partner_hand': [{'color':'R','rank':0} for _ in range(5)],
            'people': ['P0','P1'],
            'rank_copies': [3,2,2,2,1],
            'round': 1,
            'seat': 'P0'
        }
        v.update(kw)
        return v

    def rows_of(view):
        return [{'action': a} for a in view['legal_moves']]

    # 1. 安全打优先
    v = make_view()
    v['own_card_knowledge'][0] = {
        'color': 'R', 'rank': 0,
        'plausible_colors': ['R'], 'plausible_ranks': [0]
    }
    v['legal_moves'] = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}
    ]
    c = C(v)
    a = policy.suggest(c, rows_of(v))
    assert a is not None and a.get('action_type') == 'PLAY' and a.get('card_index') == 0

    # 2. 安全弃牌
    v = make_view()
    v['fireworks']['R'] = 1
    v['own_card_knowledge'][0] = {
        'color': 'R', 'rank': 0,
        'plausible_colors': ['R'], 'plausible_ranks': [0]
    }
    v['legal_moves'] = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}
    ]
    c = C(v)
    a = policy.suggest(c, rows_of(v))
    assert a is not None and a.get('action_type') == 'DISCARD' and a.get('card_index') == 0

    # 3. 有价值提示解锁搭档安全打
    v = make_view()
    v['information_tokens'] = 1
    v['partner_hand'][0] = {'color': 'R', 'rank': 0}
    v['partner_card_knowledge'][0] = {
        'color': 'R', 'rank': None,
        'plausible_colors': ['R'], 'plausible_ranks': [0,1,2,3,4]
    }
    v['legal_moves'] = [
        {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1},
        {'action_type': 'DISCARD', 'card_index': 0}
    ]
    c = C(v)
    a = policy.suggest(c, rows_of(v))
    assert a is not None and a.get('action_type') == 'REVEAL_RANK' and a.get('rank') == 0

    # 4. 无明确首选时走 fallback，优先一般弃牌
    v = make_view()
    v['information_tokens'] = 0
    v['legal_moves'] = [
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'PLAY', 'card_index': 0}
    ]
    c = C(v)
    a = policy.suggest(c, rows_of(v))
    assert a is not None and a.get('action_type') == 'DISCARD'

    # 5. 满 token 无弃牌时 fallback 选择提示
    v = make_view()
    v['information_tokens'] = 8
    v['partner_hand'][0] = {'color': 'R', 'rank': 0}
    v['partner_card_knowledge'][0] = {
        'color': 'R', 'rank': 0,
        'plausible_colors': ['R'], 'plausible_ranks': [0]
    }
    v['legal_moves'] = [
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
        {'action_type': 'PLAY', 'card_index': 0}
    ]
    c = C(v)
    a = policy.suggest(c, rows_of(v))
    assert a is not None and a.get('action_type') == 'REVEAL_COLOR' and a.get('color') == 'R'

    # 6. rows 为空时从 legal_moves 恢复候选
    v = make_view()
    v['own_card_knowledge'][0] = {
        'color': 'R', 'rank': 0,
        'plausible_colors': ['R'], 'plausible_ranks': [0]
    }
    v['legal_moves'] = [{'action_type': 'PLAY', 'card_index': 0}]
    c = C(v)
    a = policy.suggest(c, [])
    assert a is not None and a.get('action_type') == 'PLAY' and a.get('card_index') == 0
