def selftest(policy):
    class C:
        pass
    def mkview(own, pk, hand, fw, tokens):
        return {'fireworks': fw, 'own_card_knowledge': own, 'partner_card_knowledge': pk, 'partner_hand': hand, 'information_tokens': tokens}
    def unknown():
        return {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
    c1 = C()
    c1.view = mkview([{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}], [], [], {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, 5)
    c1.history = []
    c1.space = []
    r1 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}, {'action': {'action_type': 'DISCARD', 'card_index': 0}}]
    a1 = policy.suggest(c1, r1)
    assert a1 is not None and a1['action_type'] == 'PLAY' and a1['card_index'] == 0
    c2 = C()
    c2.view = mkview([unknown(), unknown()], [unknown()], [{'color': 'R', 'rank': 0}], {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, 5)
    c2.history = []
    c2.space = []
    r2 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}, {'action': {'action_type': 'DISCARD', 'card_index': 0}}, {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}}]
    a2 = policy.suggest(c2, r2)
    assert a2 is not None and a2['action_type'] == 'DISCARD'
    c3 = C()
    c3.view = mkview([unknown()], [unknown()], [{'color': 'R', 'rank': 0}], {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, 8)
    c3.history = []
    c3.space = []
    r3 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}, {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}}]
    a3 = policy.suggest(c3, r3)
    assert a3 is not None and a3['action_type'] == 'REVEAL_COLOR'
    c4 = C()
    c4.view = c1.view
    c4.history = []
    c4.space = []
    assert policy.suggest(c4, []) is None