def selftest(policy):
    class C:
        pass

    def make_view():
        return {
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'discard_pile': [],
            'deck_size': 40,
            'information_tokens': 8,
            'life_tokens': 3,
            'legal_moves': [],
            'own_card_knowledge': [],
            'partner_card_knowledge': [],
            'partner_hand': [],
            'rank_copies': [3, 2, 2, 2, 1],
            'round': 1,
            'seat': 'P0',
        }

    def unknown_knowledge():
        return {
            'color': None,
            'rank': None,
            'plausible_colors': ['R', 'Y', 'G', 'W', 'B'],
            'plausible_ranks': [0, 1, 2, 3, 4],
        }

    def known_knowledge(color=None, rank=None):
        k = unknown_knowledge()
        if color is not None:
            k['color'] = color
            k['plausible_colors'] = [color]
        if rank is not None:
            k['rank'] = rank
            k['plausible_ranks'] = [rank]
        return k

    def call(view, legal):
        c = C()
        c.view = view
        c.space = legal
        c.history = []
        rows = [{'action': a} for a in legal]
        return policy.suggest(c, rows)

    # 1. 确定安全出牌优先。
    v = make_view()
    v['own_card_knowledge'] = [known_knowledge('R', 0)] + [unknown_knowledge() for _ in range(4)]
    legal = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
    ]
    res = call(v, legal)
    assert res == {'action_type': 'PLAY', 'card_index': 0}

    # 2. 无安全出牌时，确定无用的牌可安全弃掉。
    v = make_view()
    v['fireworks']['R'] = 1
    v['own_card_knowledge'] = [known_knowledge('R', 0)] + [unknown_knowledge() for _ in range(4)]
    legal = [
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'Y', 'target_offset': 1},
    ]
    res = call(v, legal)
    assert res == {'action_type': 'DISCARD', 'card_index': 0}

    # 3. 提示可解锁搭档的安全出牌。
    v = make_view()
    v['own_card_knowledge'] = [unknown_knowledge() for _ in range(5)]
    v['partner_hand'] = [{'color': 'R', 'rank': 0}]
    v['partner_card_knowledge'] = [known_knowledge('R', None)]
    legal = [
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1},
    ]
    res = call(v, legal)
    assert res == {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}

    # 4. 无明确首选时走回退，返回合法候选之一。
    v = make_view()
    v['own_card_knowledge'] = [unknown_knowledge() for _ in range(5)]
    legal = [
        {'action_type': 'DISCARD', 'card_index': 0},
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
    ]
    res = call(v, legal)
    assert res in legal

    # 5. 仅剩一条命时，不确定出牌不应优先于弃牌。
    v = make_view()
    v['life_tokens'] = 1
    v['own_card_knowledge'] = [unknown_knowledge() for _ in range(5)]
    legal = [
        {'action_type': 'PLAY', 'card_index': 0},
        {'action_type': 'DISCARD', 'card_index': 0},
    ]
    res = call(v, legal)
    assert res == {'action_type': 'DISCARD', 'card_index': 0}

    # 6. 满 token 时无弃牌，仍返回合法提示。
    v = make_view()
    v['information_tokens'] = 8
    v['own_card_knowledge'] = [unknown_knowledge() for _ in range(5)]
    legal = [
        {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1},
        {'action_type': 'PLAY', 'card_index': 0},
    ]
    res = call(v, legal)
    assert res == {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}

    # 7. 没有任何合法动作时返回 None。
    v = make_view()
    v['legal_moves'] = []
    c = C()
    c.view = v
    c.space = []
    c.history = []
    assert policy.suggest(c, []) is None
