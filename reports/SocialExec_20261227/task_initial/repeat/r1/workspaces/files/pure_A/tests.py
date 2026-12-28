def selftest(policy):
    def make_knowledge(color=None, rank=None, colors=None, ranks=None):
        if colors is None:
            colors = [color] if color else ["R", "Y", "G", "W", "B"]
        if ranks is None:
            ranks = [rank] if rank is not None else [0, 1, 2, 3, 4]
        return {
            "color": color,
            "rank": rank,
            "plausible_colors": colors,
            "plausible_ranks": ranks,
        }

    def make_view(own=None, partner_know=None, partner_hand=None, fw=None, tokens=8):
        if own is None:
            own = [make_knowledge() for _ in range(5)]
        if partner_know is None:
            partner_know = [make_knowledge() for _ in range(5)]
        if partner_hand is None:
            partner_hand = []
        if fw is None:
            fw = {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0}
        return {
            "deck_size": 40,
            "discard_pile": [],
            "fireworks": fw,
            "information_tokens": tokens,
            "legal_moves": [],
            "life_tokens": 3,
            "own_card_knowledge": own,
            "partner_card_knowledge": partner_know,
            "partner_hand": partner_hand,
            "people": ["P0", "P1"],
            "rank_copies": [3, 2, 2, 2, 1],
            "round": 1,
            "seat": "P0",
        }

    def make_c(view):
        c = type("C", (), {})()
        c.history = []
        c.view = view
        c.space = []
        return c

    # 1. 明确安全出牌优先。
    own = [make_knowledge(color="R", rank=0) for _ in range(5)]
    c = make_c(make_view(own=own))
    rows = [
        {"action": {"action_type": "DISCARD", "card_index": 0}},
        {"action": {"action_type": "PLAY", "card_index": 0}},
    ]
    a = policy.suggest(c, rows)
    assert a["action_type"] == "PLAY" and a["card_index"] == 0

    # 2. 无安全出牌时，高价值提示优先于弃牌。
    own = [make_knowledge() for _ in range(5)]
    pk = [make_knowledge(rank=0)] + [make_knowledge() for _ in range(4)]
    hand = [{"color": "G", "rank": 0}]
    fw = {"R": 1, "Y": 0, "G": 0, "W": 0, "B": 0}
    c = make_c(make_view(own=own, partner_know=pk, partner_hand=hand, fw=fw, tokens=4))
    rows = [
        {"action": {"action_type": "DISCARD", "card_index": 0}},
        {"action": {"action_type": "REVEAL_COLOR", "color": "G", "target_offset": 1}},
    ]
    a = policy.suggest(c, rows)
    assert a["action_type"] == "REVEAL_COLOR" and a["color"] == "G"

    # 3. 无提示可用时，弃掉已过时牌。
    own = [
        make_knowledge(color="R", rank=0),
        make_knowledge(color="R", rank=2),
        make_knowledge(),
        make_knowledge(),
        make_knowledge(),
    ]
    fw = {"R": 1, "Y": 0, "G": 0, "W": 0, "B": 0}
    c = make_c(make_view(own=own, fw=fw))
    rows = [
        {"action": {"action_type": "DISCARD", "card_index": 1}},
        {"action": {"action_type": "DISCARD", "card_index": 0}},
    ]
    a = policy.suggest(c, rows)
    assert a["action_type"] == "DISCARD" and a["card_index"] == 0

    # 4. 空候选返回 None。
    c = make_c(make_view())
    assert policy.suggest(c, []) is None

    # 5. 无明确首选时由兜底返回合法候选。
    own = [make_knowledge() for _ in range(5)]
    c = make_c(make_view(own=own))
    rows = [{"action": {"action_type": "PLAY", "card_index": 2}}]
    a = policy.suggest(c, rows)
    assert a["action_type"] == "PLAY" and a["card_index"] == 2
