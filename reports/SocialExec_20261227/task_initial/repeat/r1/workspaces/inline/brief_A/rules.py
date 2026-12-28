class Rules(Program):
    def _acts(self, rows):
        return [r.get('action', r) for r in rows]
    def _prog(self, c, col):
        return c.view['fireworks'].get(col, 0)
    def _vals(self, ks, key, alt):
        return [ks[key]] if ks.get(key) is not None else ks.get(alt, [])
    def _safe(self, c, k):
        ks = c.view['own_card_knowledge'][k]
        cs = self._vals(ks, 'color', 'plausible_colors')
        rs = self._vals(ks, 'rank', 'plausible_ranks')
        if not cs or not rs:
            return False
        for col in cs:
            p = self._prog(c, col)
            if p >= 5 or any(p != r for r in rs):
                return False
        return True
    def _cost(self, c, k):
        ks = c.view['own_card_knowledge'][k]
        cs = self._vals(ks, 'color', 'plausible_colors')
        rs = self._vals(ks, 'rank', 'plausible_ranks')
        total = useful = 0
        for col in cs:
            p = self._prog(c, col)
            for r in rs:
                total += 1
                if p < 5 and p <= r:
                    useful += 1
        return 1000 if not total else useful * 1000 // total
    def _idx(self, c, a):
        i = a.get('card_index')
        return i if i is not None and 0 <= i < len(c.view.get('own_card_knowledge', [])) else None
    def suggest(self, c, rows):
        acts = self._acts(rows)
        if not acts:
            return None
        safe = []
        for a in acts:
            if a.get('action_type') == 'PLAY':
                i = self._idx(c, a)
                if i is not None and self._safe(c, i):
                    ks = c.view['own_card_knowledge'][i]
                    bonus = 1 if ks.get('color') is not None and ks.get('rank') == 4 else 0
                    safe.append((bonus, i, a))
        if safe:
            safe.sort(key=lambda x: (-x[0], x[1]))
            return safe[0][2]
        discs = [a for a in acts if a.get('action_type') == 'DISCARD' and self._idx(c, a) is not None]
        zero = [(self._idx(c, a), a) for a in discs if self._cost(c, self._idx(c, a)) == 0]
        if zero:
            zero.sort(key=lambda x: x[0])
            return zero[0][1]
        hints = [a for a in acts if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK')]
        if hints and c.view.get('information_tokens', 0) > 0:
            return hints[0]
        if discs:
            best = min(((self._cost(c, self._idx(c, a)), self._idx(c, a), a) for a in discs), key=lambda x: (x[0], x[1]))
            return best[2]
        rem = [r for r in rows if r.get('action', r).get('action_type') != 'PLAY']
        return choose_fallback(self.fallback, c, rem or rows)
    def fallback(self, c, rows):
        acts = self._acts(rows)
        for typ in ('DISCARD', 'REVEAL_COLOR', 'REVEAL_RANK', 'PLAY'):
            for a in acts:
                if a.get('action_type') == typ:
                    return a
        return acts[0] if acts else None
    def selftest(self):
        class C:
            def __init__(self, v):
                self.view = v
                self.space = v['legal_moves']
                self.history = []
        def kn(c=None, r=None):
            return {'color': c, 'rank': r, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        def mv(typ, **kw):
            d = {'action_type': typ}
            d.update(kw)
            return d
        r = Rules()
        base = {'deck_size': 40, 'discard_pile': [], 'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, 'information_tokens': 8, 'life_tokens': 3, 'own_card_knowledge': [kn('R', 0), kn()], 'partner_card_knowledge': [kn() for _ in range(5)], 'partner_hand': [{'color': 'R', 'rank': 0}, {'color': 'Y', 'rank': 1}, {'color': 'G', 'rank': 0}, {'color': 'W', 'rank': 4}, {'color': 'B', 'rank': 2}], 'people': ['P0', 'P1'], 'rank_copies': [3, 2, 2, 2, 1], 'round': 1, 'seat': 'P0'}
        m1 = [mv('PLAY', card_index=0), mv('PLAY', card_index=1), mv('DISCARD', card_index=0), mv('REVEAL_COLOR', color='R', target_offset=1)]
        base['legal_moves'] = m1
        rows1 = [{'action': a} for a in m1]
        assert r.suggest(C(base), rows1) == m1[0]
        v2 = dict(base)
        v2['fireworks'] = {'R': 2, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
        v2['own_card_knowledge'] = [kn('R', 0), kn()]
        m2 = [mv('PLAY', card_index=0), mv('DISCARD', card_index=0), mv('DISCARD', card_index=1), mv('REVEAL_COLOR', color='R', target_offset=1)]
        v2['legal_moves'] = m2
        rows2 = [{'action': a} for a in m2]
        assert r.suggest(C(v2), rows2) == m2[1]
        v3 = dict(base)
        m3 = [mv('REVEAL_COLOR', color='R', target_offset=1)]
        v3['legal_moves'] = m3
        v3['information_tokens'] = 0
        rows3 = [{'action': a} for a in m3]
        assert r.suggest(C(v3), rows3) == m3[0]