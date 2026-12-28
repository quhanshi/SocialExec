def selftest(policy):
    class C:
        pass
    colors = ["R","Y","G","W","B"]
    def base_view():
        return {
            "deck_size": 20,
            "discard_pile": [],
            "fireworks": {"R":0,"Y":0,"G":0,"W":0,"B":0},
            "information_tokens": 4,
            "life_tokens": 3,
            "own_card_knowledge": [{"color":None,"plausible_colors":colors[:],"plausible_ranks":[0,1,2,3,4],"rank":None} for _ in range(5)],
            "partner_card_knowledge": [{"color":None,"plausible_colors":colors[:],"plausible_ranks":[0,1,2,3,4],"rank":None} for _ in range(1)],
            "partner_hand": [{"color":"R","rank":1}],
            "people": ["P0","P1"],
            "rank_copies": [3,2,2,2,1],
            "round": 1,
            "seat": "P0"
        }

    v = base_view()
    v["own_card_knowledge"][0] = {"color":"R","plausible_colors":["R"],"plausible_ranks":[0],"rank":0}
    rows = [
        {"action":{"action_type":"PLAY","card_index":0}},
        {"action":{"action_type":"DISCARD","card_index":1}},
        {"action":{"action_type":"REVEAL_COLOR","color":"R","target_offset":1}}
    ]
    c = C(); c.view = v; c.space = tuple(r["action"] for r in rows); c.step = 1; c.history = (); c.memory = None
    a = policy.suggest(c, rows)
    assert a["action_type"] == "PLAY" and a["card_index"] == 0

    v = base_view()
    v["information_tokens"] = 1
    rows = [
        {"action":{"action_type":"PLAY","card_index":0}},
        {"action":{"action_type":"DISCARD","card_index":0}},
        {"action":{"action_type":"REVEAL_COLOR","color":"R","target_offset":1}}
    ]
    c = C(); c.view = v; c.space = tuple(r["action"] for r in rows); c.step = 2; c.history = (); c.memory = None
    a = policy.suggest(c, rows)
    assert a["action_type"] == "DISCARD"

    v = base_view()
    v["information_tokens"] = 8
    v["partner_hand"] = [{"color":"R","rank":0}]
    v["partner_card_knowledge"] = [{"color":None,"plausible_colors":colors[:],"plausible_ranks":[0],"rank":0}]
    rows = [
        {"action":{"action_type":"PLAY","card_index":0}},
        {"action":{"action_type":"REVEAL_COLOR","color":"R","target_offset":1}},
        {"action":{"action_type":"REVEAL_RANK","rank":0,"target_offset":1}}
    ]
    c = C(); c.view = v; c.space = tuple(r["action"] for r in rows); c.step = 3; c.history = (); c.memory = None
    a = policy.suggest(c, rows)
    assert a["action_type"] == "REVEAL_COLOR" and a["color"] == "R"

    v = base_view()
    v["partner_hand"] = [{"color":"R","rank":0}]
    v["partner_card_knowledge"] = [{"color":"R","plausible_colors":["R"],"plausible_ranks":[0],"rank":0}]
    c = C(); c.view = v; c.space = (); c.step = 4; c.history = (); c.memory = None
    p = policy.forecast(c, {"action_type":"PLAY","card_index":0})
    assert 0.0 <= p <= 1.0 and p > 0.5

    v = base_view()
    v["information_tokens"] = 8
    ev = policy.check_candidate(v, {"action_type":"DISCARD","card_index":0})
    assert ev is not None

    v2 = base_view()
    v2["information_tokens"] = 4
    v2["partner_hand"] = [{"color":"R","rank":0}]
    ev2 = policy.check_candidate(v2, {"action_type":"REVEAL_COLOR","color":"B","target_offset":1})
    assert ev2 is not None
    ev3 = policy.check_candidate(v2, {"action_type":"REVEAL_COLOR","color":"R","target_offset":1})
    assert ev3 is None

    v = base_view()
    c = C(); c.view = v; c.space = (); c.step = 5; c.history = (); c.memory = None
    rows = [
        {"action":{"action_type":"PLAY","card_index":0}},
        {"action":{"action_type":"DISCARD","card_index":1}}
    ]
    a = policy.fallback(c, rows)
    assert a == rows[0]["action"] or a == rows[1]["action"]
