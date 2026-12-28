class Rules(Program):
    COLORS = ['R', 'Y', 'G', 'W', 'B']
    RANKS = [0, 1, 2, 3, 4]

    def _view(self, c):
        return getattr(c, 'view', {}) or {}

    def _actions_from_rows(self, rows):
        out = []
        if not rows:
            return out
        for row in rows:
            if isinstance(row, dict):
                if 'action' in row:
                    a = row['action']
                elif 'action_type' in row:
                    a = row
                else:
                    continue
                if isinstance(a, dict):
                    out.append(a)
        return out

    def _colors(self, k):
        if not isinstance(k, dict):
            return list(self.COLORS)
        cs = k.get('plausible_colors')
        if cs:
            return list(cs)
        c0 = k.get('color')
        if c0:
            return [c0]
        return list(self.COLORS)

    def _ranks(self, k):
        if not isinstance(k, dict):
            return list(self.RANKS)
        rs = k.get('plausible_ranks')
        if rs:
            return list(rs)
        r0 = k.get('rank')
        if r0 is not None:
            return [r0]
        return list(self.RANKS)

    def _knowledge_safe(self, v, k):
        fw = v.get('fireworks', {}) or {}
        cs = self._colors(k)
        rs = self._ranks(k)
        if not cs or not rs:
            return False
        for col in cs:
            cur = fw.get(col, 0)
            if cur >= 5:
                return False
            for r in rs:
                if r != cur:
                    return False
        return True

    def _own_safe(self, v, idx):
        own = v.get('own_card_knowledge', []) or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(own):
            return False
        return self._knowledge_safe(v, own[idx])

    def _discard_safe(self, v, idx):
        own = v.get('own_card_knowledge', []) or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(own):
            return False
        k = own[idx]
        fw = v.get('fireworks', {}) or {}
        cs = self._colors(k)
        rs = self._ranks(k)
        if not cs or not rs:
            return False
        for col in cs:
            cur = fw.get(col, 0)
            if cur >= 5:
                continue
            for r in rs:
                if r >= cur:
                    return False
        return True

    def _play_prob(self, v, idx):
        own = v.get('own_card_knowledge', []) or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(own):
            return 0.0
        k = own[idx]
        fw = v.get('fireworks', {}) or {}
        cs = self._colors(k)
        rs = self._ranks(k)
        total = len(cs) * len(rs)
        if total == 0:
            return 0.0
        safe = 0
        for col in cs:
            cur = fw.get(col, 0)
            if cur >= 5:
                continue
            for r in rs:
                if r == cur:
                    safe += 1
        return safe / float(total)

    def _discard_danger(self, v, idx):
        own = v.get('own_card_knowledge', []) or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(own):
            return 100.0
        if self._discard_safe(v, idx):
            return -100.0
        k = own[idx]
        fw = v.get('fireworks', {}) or {}
        cs = self._colors(k)
        rs = self._ranks(k)
        danger = 0.0
        for col in cs:
            cur = fw.get(col, 0)
            for r in rs:
                if cur >= 5:
                    continue
                if r == cur:
                    danger += 10.0
                elif r > cur:
                    danger += 1.0
        if len(cs) == 1 and len(rs) == 1:
            danger += 5.0
        danger -= 0.01 * (len(cs) * len(rs))
        return danger

    def _completion_bonus(self, v, idx):
        own = v.get('own_card_knowledge', []) or []
        if not isinstance(idx, int) or idx < 0 or idx >= len(own):
            return 0
        k = own[idx]
        cs = self._colors(k)
        if len(cs) == 1:
            fw = v.get('fireworks', {}) or {}
            if fw.get(cs[0], 0) == 4:
                return 1
        return 0

    def _best_safe_play(self, v, acts):
        cands = []
        for a in acts:
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                if isinstance(idx, int) and self._own_safe(v, idx):
                    cands.append((self._completion_bonus(v, idx), -idx, a))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return cands[0][2]

    def _best_useless_discard(self, v, acts):
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                if isinstance(idx, int) and self._discard_safe(v, idx):
                    return a
        return None

    def _hint_sim(self, v, a):
        ph = v.get('partner_hand', []) or []
        pk = v.get('partner_card_knowledge', []) or []
        if len(ph) != len(pk):
            return 0, 0
        atype = a.get('action_type')
        if atype == 'REVEAL_COLOR':
            col = a.get('color')
        elif atype == 'REVEAL_RANK':
            rk = a.get('rank')
        else:
            return 0, 0
        before = 0
        after = 0
        matches = 0
        for j, card in enumerate(ph):
            k = pk[j]
            if self._knowledge_safe(v, k):
                before += 1
            cs = self._colors(k)
            rs = self._ranks(k)
            if atype == 'REVEAL_COLOR':
                if card.get('color') == col:
                    matches += 1
                    cs = [col]
                else:
                    cs = [x for x in cs if x != col]
            else:
                if card.get('rank') == rk:
                    matches += 1
                    rs = [rk]
                else:
                    rs = [x for x in rs if x != rk]
            nk = {'plausible_colors': cs, 'plausible_ranks': rs}
            if cs and rs and self._knowledge_safe(v, nk):
                after += 1
        return after - before, matches

    def _best_useful_hint(self, v, acts):
        best = None
        best_key = None
        for a in acts:
            if a.get('action_type') not in ('REVEAL_COLOR', 'REVEAL_RANK'):
                continue
            gain, matches = self._hint_sim(v, a)
            if gain > 0:
                key = (gain, matches)
                if best is None or key > best_key:
                    best = a
                    best_key = key
        return best

    def _best_reveal(self, v, acts):
        best = None
        best_m = -1
        for a in acts:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                _, matches = self._hint_sim(v, a)
                if matches > best_m:
                    best_m = matches
                    best = a
        return best

    def _best_discard_by_danger(self, v, acts):
        cands = []
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                if isinstance(idx, int):
                    cands.append((self._discard_danger(v, idx), idx, a))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1]))
        return cands[0][2]

    def _best_play_by_prob(self, v, acts):
        cands = []
        for a in acts:
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                if isinstance(idx, int):
                    cands.append((self._play_prob(v, idx), -idx, a))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return cands[0][2]

    def fallback(self, c, rows):
        acts = self._actions_from_rows(rows)
        if not acts:
            return None
        v = self._view(c)
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                if isinstance(idx, int) and self._discard_safe(v, idx):
                    return a
        d = self._best_discard_by_danger(v, acts)
        if d is not None:
            return d
        r = self._best_reveal(v, acts)
        if r is not None:
            return r
        p = self._best_play_by_prob(v, acts)
        if p is not None:
            return p
        return acts[0]

    def suggest(self, c, rows):
        acts = self._actions_from_rows(rows)
        if not acts:
            return None
        v = self._view(c)
        a = self._best_safe_play(v, acts)
        if a is not None:
            return a
        a = self._best_useless_discard(v, acts)
        if a is not None:
            return a
        a = self._best_useful_hint(v, acts)
        if a is not None:
            return a
        remaining = rows if rows else [{'action': x} for x in acts]
        if hasattr(self, 'choose_fallback'):
            return self.choose_fallback(self.fallback, c, remaining)
        return self.fallback(c, remaining)

    def selftest(self):
        class C:
            def __init__(self, view):
                self.view = view
                self.history = []
                self.space = []

        old_cf = getattr(self, 'choose_fallback', None)
        self.choose_fallback = lambda fn, cc, rr: fn(cc, rr)
        try:
            base_fw = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
            unknown = {
                'color': None, 'rank': None,
                'plausible_colors': ['R', 'Y', 'G', 'W', 'B'],
                'plausible_ranks': [0, 1, 2, 3, 4]
            }
            known_r0 = {
                'color': 'R', 'rank': 0,
                'plausible_colors': ['R'], 'plausible_ranks': [0]
            }

            v1 = {
                'fireworks': dict(base_fw),
                'information_tokens': 8,
                'life_tokens': 3,
                'own_card_knowledge': [known_r0, dict(unknown)],
                'partner_hand': [],
                'partner_card_knowledge': [],
                'people': ['P0', 'P1'],
                'seat': 'P0'
            }
            c1 = C(v1)
            rows1 = [
                {'action': {'action_type': 'DISCARD', 'card_index': 1}},
                {'action': {'action_type': 'PLAY', 'card_index': 0}}
            ]
            a1 = self.suggest(c1, rows1)
            assert a1 is not None and a1.get('action_type') == 'PLAY' and a1.get('card_index') == 0

            fw2 = dict(base_fw)
            fw2['R'] = 1
            v2 = {
                'fireworks': fw2,
                'information_tokens': 8,
                'life_tokens': 3,
                'own_card_knowledge': [known_r0, dict(unknown)],
                'partner_hand': [],
                'partner_card_knowledge': [],
                'people': ['P0', 'P1'],
                'seat': 'P0'
            }
            c2 = C(v2)
            rows2 = [
                {'action': {'action_type': 'PLAY', 'card_index': 1}},
                {'action': {'action_type': 'DISCARD', 'card_index': 0}}
            ]
            a2 = self.suggest(c2, rows2)
            assert a2 is not None and a2.get('action_type') == 'DISCARD' and a2.get('card_index') == 0

            v3 = {
                'fireworks': dict(base_fw),
                'information_tokens': 8,
                'life_tokens': 3,
                'own_card_knowledge': [dict(unknown)],
                'partner_hand': [],
                'partner_card_knowledge': [],
                'people': ['P0', 'P1'],
                'seat': 'P0'
            }
            c3 = C(v3)
            rows3 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}]
            a3 = self.suggest(c3, rows3)
            assert a3 is not None and a3.get('action_type') == 'PLAY' and a3.get('card_index') == 0

            v4 = dict(v3)
            v4['life_tokens'] = 1
            v4['information_tokens'] = 4
            v4['own_card_knowledge'] = [dict(unknown), dict(unknown)]
            c4 = C(v4)
            rows4 = [
                {'action': {'action_type': 'PLAY', 'card_index': 0}},
                {'action': {'action_type': 'DISCARD', 'card_index': 1}}
            ]
            a4 = self.suggest(c4, rows4)
            assert a4 is not None and a4.get('action_type') == 'DISCARD' and a4.get('card_index') == 1

            assert self.suggest(c1, []) is None
        finally:
            if old_cf is None:
                try:
                    del self.choose_fallback
                except AttributeError:
                    pass
            else:
                self.choose_fallback = old_cf