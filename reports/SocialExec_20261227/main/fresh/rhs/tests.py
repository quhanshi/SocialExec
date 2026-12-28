def selftest(policy):
    class C:
        pass

    def mkview(hist, role='hider', round_no=None, max_rounds=50):
        rn = round_no if round_no is not None else (len(hist) + 1)
        return {
            'cumulative_payoff': 0,
            'max_rounds': max_rounds,
            'people': ['seeker', 'hider'],
            'role': role,
            'round': rn,
            'round_no': rn,
            'seat': role,
            'round_history': list(hist),
        }

    def mkrows(extra=False):
        if extra:
            return [
                {'action': {'action': 0, 'tag': 'a'}},
                {'action': {'action': 1, 'tag': 'b'}},
            ]
        return [
            {'action': {'action': 0}},
            {'action': {'action': 1}},
        ]

    def mkhist(opp_seq, mine_seq=None):
        if mine_seq is None:
            mine_seq = [i % 2 for i in range(len(opp_seq))]
        out = []
        for i, o in enumerate(opp_seq):
            m = mine_seq[i]
            out.append({
                'round': i + 1,
                'my_choice': m,
                'opponent_choice': o,
                'my_payoff': 1 if m != o else -1,
            })
        return out

    # 1. hider: opponent always plays 1 with alternating own history
    hist = mkhist([1] * 20)
    view = mkview(hist, 'hider')
    c = C()
    c.view = view
    c.rows = mkrows()
    c.space = ({'action': 0}, {'action': 1})
    c.step = 20
    c.history = ()
    snap = deepcopy(c.view)
    res = policy.suggest(c, c.rows)
    assert res == {'action': 0}, res
    assert c.view == snap
    p = policy.forecast(c, {'action': 0})
    assert 0.0 <= p <= 1.0 and p > 0.8, p

    # 2. seeker: same history should pick 1
    c2 = C()
    c2.view = mkview(hist, 'seeker')
    c2.history = ()
    res2 = policy.suggest(c2, mkrows())
    assert res2 == {'action': 1}, res2

    # 3. hider vs opponent always 0 -> pick 1
    hist0 = mkhist([0] * 20)
    c0 = C()
    c0.view = mkview(hist0, 'hider')
    c0.history = ()
    p0 = policy.forecast(c0, {'action': 1})
    assert 0.0 <= p0 < 0.3, p0
    res0 = policy.suggest(c0, mkrows())
    assert res0 == {'action': 1}, res0

    # 4. empty history: neutral forecast, legal action
    ce = C()
    ce.view = mkview([], 'hider')
    ce.history = ()
    pe = policy.forecast(ce, {'action': 0})
    assert pe == 0.5, pe
    res_e = policy.suggest(ce, mkrows())
    assert res_e == {'action': 0} or res_e == {'action': 1}, res_e

    # 5. nested action objects are preserved
    rows2 = mkrows(extra=True)
    c3 = C()
    c3.view = mkview(hist0, 'hider')
    c3.history = ()
    res3 = policy.suggest(c3, rows2)
    assert isinstance(res3, dict) and res3.get('tag') == 'b', res3

    # 6. check_candidate: only certain conflicts reported
    v = mkview([], 'hider')
    assert policy.check_candidate(v, {'action': 0}) is None
    assert policy.check_candidate(v, {'action': 1}) is None
    e1 = policy.check_candidate(v, {'action': 2})
    assert isinstance(e1, str) and len(e1) > 0
    e2 = policy.check_candidate(v, {})
    assert isinstance(e2, str) and len(e2) > 0
    e3 = policy.check_candidate(v, 'bad')
    assert isinstance(e3, str) and len(e3) > 0
    vover = mkview([], 'hider', round_no=51, max_rounds=50)
    e4 = policy.check_candidate(vover, {'action': 0})
    assert isinstance(e4, str) and len(e4) > 0

    # 7. fallback returns a legal action object
    cf = C()
    cf.view = mkview([], 'hider')
    cf.history = ()
    rf = policy.fallback(cf, mkrows())
    assert rf == {'action': 0} or rf == {'action': 1}, rf

    # 8. history supplied only via c.history events
    events = tuple(
        ('event', str(i + 1), {
            'round': i + 1,
            'my_choice': i % 2,
            'opponent_choice': 1,
            'my_payoff': 1 if (i % 2) != 1 else -1,
        }, {})
        for i in range(12)
    )
    cev = C()
    cev.view = mkview([], 'hider')
    cev.history = events
    pev = policy.forecast(cev, {'action': 0})
    assert 0.0 <= pev <= 1.0 and pev > 0.7, pev
    res_ev = policy.suggest(cev, mkrows())
    assert res_ev == {'action': 0}, res_ev

    # 9. review never blocks by default
    assert policy.review(v, {'action': 0}) is False

    # 10. forecast never mutates the view
    snapv = deepcopy(ce.view)
    policy.forecast(ce, {'action': 1})
    assert ce.view == snapv
