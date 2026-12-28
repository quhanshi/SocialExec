def selftest(policy):
    class C:
        pass

    def k(color=None, rank=None, pc=None, pr=None):
        if pc is None:
            pc = ["R", "Y", "G", "W", "B"] if color is None else [color]
        if pr is None:
            pr = [0, 1, 2, 3, 4] if rank is None else [rank]
        return {"color": color, "rank": rank, "plausible_colors": pc, "plausible_ranks": pr}

    def base_view(own, partner_hand, partner_knowledge, fw, tokens=8, lives=3):
        return {
            "deck_size": 10,
            "discard_pile": [],
            "fireworks": fw,
            "information_tokens": tokens,
            "legal_moves": [],
            "life_tokens": lives,
            "own_card_knowledge": own,
            "partner_card_knowledge": partner_knowledge,
            "partner_hand": partner_hand,
            "people": ["P0", "P1"],
            "rank_copies": [3, 2, 2, 2, 1],
            "round": 1,
            "seat": "P0",
        }

    c = C()
    fw0 = {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0}

    c.view = base_view([k("R", 0)], [{"color": "Y", "rank": 1}], [k()], fw0)
    rows = [
        {"action": {"action_type": "PLAY", "card_index": 0}},
        {"action": {"action_type": "DISCARD", "card_index": 0}},
    ]
    res = policy.suggest(c, rows)
    assert res == rows[0]["action"]

    fw2 = {"R": 2, "Y": 0, "G": 0, "W": 0, "B": 0}
    c.view = base_view([k("R", 0)], [{"color": "Y", "rank": 1}], [k()], fw2)
    rows = [
        {"action": {"action_type": "PLAY", "card_index": 0}},
        {"action": {"action_type": "DISCARD", "card_index": 0}},
    ]
    res = policy.suggest(c, rows)
    assert res == rows[1]["action"]

    c.view = base_view([k()], [{"color": "Y", "rank": 0}], [k()], fw0)
    rows = [
        {"action": {"action_type": "PLAY", "card_index": 0}},
        {"action": {"action_type": "REVEAL_COLOR", "color": "Y", "target_offset": 1}},
        {"action": {"action_type": "REVEAL_RANK", "rank": 0, "target_offset": 1}},
    ]
    res = policy.suggest(c, rows)
    assert res in [r["action"] for r in rows]
    assert res.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK")

    fw1 = {"R": 1, "Y": 0, "G": 0, "W": 0, "B": 0}
    c.view = base_view([k("R", 0)], [], [], fw1, tokens=8)
    rows = [{"action": {"action_type": "PLAY", "card_index": 0}}]
    res = policy.suggest(c, rows)
    assert res == rows[0]["action"]

    c.view = base_view([k()], [{"color": "R", "rank": 0}], [k()], fw0)
    rows = [{"action": {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1}}]
    res = policy.suggest(c, rows)
    assert res == rows[0]["action"]

    return True
