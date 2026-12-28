def selftest(policy):
    class C:
        pass
    rows = [{'action': 0}, {'action': 1}]
    c = C()
    c.view = {'role': 'hider', 'round_history': [], 'round_no': 1, 'max_rounds': 50}
    c.step = 1
    c.history = []
    r = policy.suggest(c, [{'action': 1}])
    assert r == 1
    r = policy.suggest(c, rows)
    assert r in (0, 1)
    hist = [(i, 0, 1, -1) for i in range(1, 7)]
    c2 = C()
    c2.view = {'role': 'seeker', 'round_history': hist, 'round_no': 7, 'max_rounds': 50}
    c2.step = 7
    c2.history = []
    rows_copy = [dict(r) for r in rows]
    hist_copy = list(hist)
    r = policy.suggest(c2, rows)
    assert r == 1
    assert rows == rows_copy
    assert hist == hist_copy
    c3 = C()
    c3.view = {'role': 'hider', 'round_history': hist, 'round_no': 7, 'max_rounds': 50}
    c3.step = 7
    c3.history = []
    r = policy.suggest(c3, rows)
    assert r == 0
    hist0 = [(i, 0, 0, 1) for i in range(1, 7)]
    c4 = C()
    c4.view = {'role': 'seeker', 'round_history': hist0, 'round_no': 7, 'max_rounds': 50}
    c4.step = 7
    c4.history = []
    assert policy.suggest(c4, rows) == 0
    c5 = C()
    c5.view = {'role': 'hider', 'round_history': hist0, 'round_no': 7, 'max_rounds': 50}
    c5.step = 7
    c5.history = []
    assert policy.suggest(c5, rows) == 1
    r = policy.fallback(c, rows)
    assert r in (0, 1)
    histd = [{'round': i, 'my_choice': 0, 'opponent_choice': 1, 'my_payoff': -1} for i in range(1, 7)]
    c6 = C()
    c6.view = {'role': 'seeker', 'round_history': histd, 'round_no': 7, 'max_rounds': 50}
    c6.step = 7
    c6.history = []
    assert policy.suggest(c6, rows) == 1
    c7 = C()
    c7.view = {'role': 'seeker', 'round_history': [], 'round_no': 50, 'max_rounds': 50}
    c7.step = 50
    c7.history = []
    assert policy.suggest(c7, rows) in (0, 1)