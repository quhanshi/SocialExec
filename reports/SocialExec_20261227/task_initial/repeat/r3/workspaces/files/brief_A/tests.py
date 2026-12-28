def selftest(policy):
    class C:
        pass

    def make(legal, knowledge=None, partner=None, tokens=8):
        c = C()
        c.history = []
        c.space = list(legal)
        c.view = {
            "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
            "information_tokens": tokens,
            "life_tokens": 3,
            "own_card_knowledge": knowledge or [
                {"color": "R", "rank": 0, "plausible_colors": ["R"], "plausible_ranks": [0]},
                {"color": None, "rank": None, "plausible_colors": ["R", "Y", "G", "W", "B"], "plausible_ranks": [0, 1, 2, 3, 4]}
            ],
            "partner_hand": partner if partner is not None else [{"color": "R", "rank": 0}, {"color": "Y", "rank": 1}],
            "partner_card_knowledge": [{}, {}],
            "discard_pile": [],
            "deck_size": 40,
            "legal_moves": list(legal)
        }
        return c

    play = {"action_type": "PLAY", "card_index": 0}
    disc = {"action_type": "DISCARD", "card_index": 1}
    hint = {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1}

    c = make([play, disc, hint])
    rows = [{"action": a} for a in c.view["legal_moves"]]
    assert policy.suggest(c, rows) == play

    unknown = [
        {"color": None, "rank": None, "plausible_colors": ["R", "Y", "G", "W", "B"], "plausible_ranks": [0, 1, 2, 3, 4]},
        {"color": None, "rank": None, "plausible_colors": ["R", "Y", "G", "W", "B"], "plausible_ranks": [0, 1, 2, 3, 4]}
    ]
    c2 = make([play, disc, hint], knowledge=unknown)
    rows2 = [{"action": a} for a in c2.view["legal_moves"]]
    assert policy.suggest(c2, rows2) == hint

    c3 = make([play, disc], knowledge=unknown, tokens=0)
    rows3 = [{"action": a} for a in c3.view["legal_moves"]]
    assert policy.suggest(c3, rows3) == disc

    assert policy.suggest(c3, []) is None
    assert policy.fallback(c3, [{"action": hint}]) == hint
