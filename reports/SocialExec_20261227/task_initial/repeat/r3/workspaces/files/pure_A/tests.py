def selftest(policy):
    class C:
        def __init__(self, view, space):
            self.view = view
            self.space = space
            self.history = []

    def k(color=None, rank=None):
        return {
            "color": color,
            "rank": rank,
            "plausible_colors": [color] if color else ["R", "Y", "G", "W", "B"],
            "plausible_ranks": [rank] if rank is not None else [0, 1, 2, 3, 4],
        }

    def base_view(own, fireworks=None, life=3, tokens=8, partner_hand=None, partner_knowledge=None, space=None):
        if fireworks is None:
            fireworks = {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0}
        if partner_hand is None:
            partner_hand = [
                {"color": "R", "rank": 0},
                {"color": "Y", "rank": 1},
                {"color": "G", "rank": 2},
                {"color": "W", "rank": 3},
                {"color": "B", "rank": 4},
            ]
        if partner_knowledge is None:
            partner_knowledge = [k() for _ in range(5)]
        return {
            "deck_size": 40,
            "discard_pile": [],
            "fireworks": fireworks,
            "information_tokens": tokens,
            "legal_moves": space or [],
            "life_tokens": life,
            "own_card_knowledge": own,
            "partner_card_knowledge": partner_knowledge,
            "partner_hand": partner_hand,
            "people": ["P0", "P1"],
            "rank_copies": [3, 2, 2, 2, 1],
            "round": 1,
            "seat": "P0",
        }

    def rows_of(space):
        return [{"action": a} for a in space]

    own1 = [k("R", 0), k(), k(), k(), k()]
    play0 = {"action_type": "PLAY", "card_index": 0}
    discard0 = {"action_type": "DISCARD", "card_index": 0}
    space1 = [play0, discard0]
    c1 = C(base_view(own1, space=space1), space1)
    a1 = policy.suggest(c1, rows_of(space1))
    assert a1["action_type"] == "PLAY" and a1["card_index"] == 0

    own2 = [k("R", 0), k(), k(), k(), k()]
    play1 = {"action_type": "PLAY", "card_index": 1}
    discard0b = {"action_type": "DISCARD", "card_index": 0}
    space2 = [play1, discard0b]
    c2 = C(base_view(own2, fireworks={"R": 1, "Y": 0, "G": 0, "W": 0, "B": 0}, space=space2), space2)
    a2 = policy.suggest(c2, rows_of(space2))
    assert a2["action_type"] == "DISCARD" and a2["card_index"] == 0

    own3 = [k(), k(), k(), k(), k()]
    play0c = {"action_type": "PLAY", "card_index": 0}
    discard0c = {"action_type": "DISCARD", "card_index": 0}
    space3 = [play0c, discard0c]
    c3 = C(base_view(own3, life=1, space=space3), space3)
    a3 = policy.suggest(c3, rows_of(space3))
    assert a3["action_type"] == "DISCARD"

    hint_r = {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1}
    own4 = [k(), k(), k(), k(), k()]
    play0d = {"action_type": "PLAY", "card_index": 0}
    discard0d = {"action_type": "DISCARD", "card_index": 0}
    space4 = [play0d, discard0d, hint_r]
    c4 = C(base_view(own4, space=space4), space4)
    a4 = policy.suggest(c4, rows_of(space4))
    assert a4["action_type"] == "REVEAL_COLOR" and a4["color"] == "R"

    c5 = C(base_view([k(), k(), k(), k(), k()], space=[]), space=[])
    assert policy.suggest(c5, []) is None

    noop = {"action_type": "NOOP"}
    c6 = C(base_view([k(), k(), k(), k(), k()], space=[noop]), [noop])
    a6 = policy.suggest(c6, rows_of([noop]))
    assert a6["action_type"] == "NOOP"
