class Rules(Program):
    def _rs(self, c, rows):
        rs = [r for r in (rows or []) if isinstance(r, dict) and isinstance(r.get('action'), dict)]
        if not rs:
            rs = [{'action': a} for a in (c.view.get('legal_moves') or [])]
        return rs

    def _safe(self, c, i):
        ks = c.view.get('own_card_knowledge') or []
        if not isinstance(i, int) or i < 0 or i >= len(ks):
            return False
        k = ks[i]
        fw = c.view.get('fireworks') or {}
        ranks = k.get('plausible_ranks') or []
        if not ranks:
            return False
        col = k.get('color')
        if col is not None:
            t = fw.get(col, 0)
            return all(r == t for r in ranks)
        cols = k.get('plausible_colors') or []
        return len(ranks) == 1 and bool(cols) and all(fw.get(x, 0) == ranks[0] for x in cols)

    def _hs(self, c, a):
        v = c.view
        fw = v.get('fireworks') or {}
        ph = v.get('partner_hand') or []
        pk = v.get('partner_card_knowledge') or []
        typ = a.get('action_type')
        prop = a.get('color') if typ == 'REVEAL_COLOR' else a.get('rank')
        if prop is None:
            return 0
        s = 0
        for i, card in enumerate(ph):
            k = pk[i] if i < len(pk) else {}
            if typ == 'REVEAL_COLOR':
                matched = card.get('color') == prop
                known = k.get('color') == prop
            else:
                matched = card.get('rank') == prop
                known = k.get('rank') == prop
            if not matched:
                continue
            playable = fw.get(card.get('color'), 0) == card.get('rank')
            if playable and not known:
                s += 10
            elif not playable and not known:
                s -= 2
        return s

    def _ds(self, c, i):
        ks = c.view.get('own_card_knowledge') or []
        if not isinstance(i, int) or i < 0 or i >= len(ks):
            return -100
        k = ks[i]
        fw = c.view.get('fireworks') or {}
        col = k.get('color')
        if col is None:
            return 0
        f = fw.get(col, 0)
        if f >= 5:
            return 10
        r = k.get('rank')
        if r is not None:
            if r < f:
                return 9
            if r == f:
                return -10
            return -1
        ranks = k.get('plausible_ranks') or []
        if ranks and all(x < f for x in ranks):
            return 8
        if f in ranks:
            return -5
        return 0

    def fallback(self, c, rows):
        if not rows:
            return None
        r = rows[0]
        return r.get('action') if isinstance(r, dict) and isinstance(r.get('action'), dict) else r

    def suggest(self, c, rows):
        rs = self._rs(c, rows)
        acts = [r['action'] for r in rs]
        for a in acts:
            if a.get('action_type') == 'PLAY' and self._safe(c, a.get('card_index')):
                return a
        best, bs = None, 0
        for a in acts:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                s = self._hs(c, a)
                if s > bs:
                    best, bs = a, s
        if best is not None:
            return best
        best, bs = None, -100
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                s = self._ds(c, a.get('card_index'))
                if s > bs:
                    best, bs = a, s
        if best is not None:
            return best
        remaining = [r for r in rs if r['action'].get('action_type') != 'PLAY'] or rs
        return choose_fallback(self.fallback, c, remaining) if remaining else None

    def selftest(self):
        def make(acts, fw, own, ph, pk, tokens=8):
            class C:
                pass
            c = C()
            c.history = []
            c.space = acts
            c.view = {'legal_moves': acts, 'fireworks': fw, 'own_card_knowledge': own,
                      'partner_hand': ph, 'partner_card_knowledge': pk, 'information_tokens': tokens}
            return c

        unknown = {'color': None, 'rank': None,
                   'plausible_colors': ['R', 'Y', 'G', 'W', 'B'],
                   'plausible_ranks': [0, 1, 2, 3, 4]}
        fw = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
        a0 = {'action_type': 'PLAY', 'card_index': 0}
        a1 = {'action_type': 'DISCARD', 'card_index': 0}
        a2 = {'action_type': 'REVEAL_COLOR', 'color': 'G', 'target_offset': 1}
        a3 = {'action_type': 'REVEAL_RANK', 'rank': 4, 'target_offset': 1}
        # 安全播放优先
        acts = [a0, a1]
        own = [{'color': 'R', 'rank': None, 'plausible_colors': ['R'], 'plausible_ranks': [1]}]
        c = make(acts, {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}, own, [], [])
        r = self.suggest(c, [{'action': a} for a in acts])
        assert r == a0
        # 可立即播放的队友牌优先提示
        acts = [a1, a2]
        c = make(acts, fw, [unknown], [{'color': 'G', 'rank': 0}], [unknown])
        r = self.suggest(c, [{'action': a} for a in acts])
        assert r == a2
        # 无明确首选时交给兜底，并保持合法
        acts = [a2, a3]
        c = make(acts, fw, [unknown], [{'color': 'G', 'rank': 4}], [unknown])
        r = self.suggest(c, [{'action': a} for a in acts])
        assert r in acts
