def selftest(policy):
    class C:
        pass

    def make(role, opp_seq, my_seq=None, max_rounds=50, cum=0, dict_hist=False):
        if my_seq is None:
            my_seq = [0] * len(opp_seq)
        hist = []
        for i in range(len(opp_seq)):
            m = my_seq[i]
            o = opp_seq[i]
            if dict_hist:
                hist.append({'round': i + 1, 'my_choice': m, 'opponent_choice': o, 'my_payoff': 0})
            else:
                hist.append((i + 1, m, o, 0))
        c = C()
        c.view = {
            'cumulative_payoff': cum,
            'max_rounds': max_rounds,
            'people': ['seeker', 'hider'],
            'role': role,
            'round': len(hist) + 1,
            'round_history': hist,
            'round_no': len(hist) + 1,
            'seat': role
        }
        c.step = len(hist) + 1
        c.space = ({'action': 0}, {'action': 1})
        return c

    native0 = {'action': 0}
    native1 = {'action': 1}
    rows = [{'action': native0}, {'action': native1}]

    c = make('hider', [])
    a = policy.suggest(c, rows)
    assert a in (native0, native1)

    c = make('seeker', [0] * 20)
    a = policy.suggest(c, rows)
    assert a == native0, ('seeker fixed0', a)

    c = make('hider', [0] * 20)
    a = policy.suggest(c, rows)
    assert a == native1, ('hider fixed0', a)

    c = make('seeker', [1] * 20)
    a = policy.suggest(c, rows)
    assert a == native1, ('seeker fixed1', a)

    c = make('hider', [1] * 20)
    a = policy.suggest(c, rows)
    assert a == native0, ('hider fixed1', a)

    c = make('seeker', [0, 1, 0, 1, 0, 1, 0, 1])
    a = policy.suggest(c, rows)
    assert a == native0, ('seeker alt', a)

    c = make('hider', [0, 1, 0, 1, 0, 1, 0, 1])
    a = policy.suggest(c, rows)
    assert a == native1, ('hider alt', a)

    c = make('seeker', [0] * 10, dict_hist=True)
    a = policy.suggest(c, rows)
    assert a in (native0, native1)

    c = make('hider', [0] * 49, max_rounds=50)
    a = policy.suggest(c, rows)
    assert a in (native0, native1)

    rows2 = [{'action': native1}, {'action': native0}]
    c = make('seeker', [0] * 10)
    a = policy.suggest(c, rows2)
    assert a == native0
    assert a in [r['action'] for r in rows2]

    c = make('seeker', [0, 1, 0, 1])
    before_rows = [dict(r) for r in rows]
    before_hist = list(c.view['round_history'])
    policy.suggest(c, rows)
    assert rows == before_rows
    assert c.view['round_history'] == before_hist

    a = policy.fallback(c, rows)
    assert a in (native0, native1)

    return True
