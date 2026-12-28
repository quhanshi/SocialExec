class Rules(Program):
    def _act(self, row):
        if isinstance(row, dict) and 'action' in row:
            return row['action']
        return row

    def _safe(self, k, fw):
        if k.get('color') is not None:
            cols = [k.get('color')]
        else:
            cols = k.get('plausible_colors') or list(fw.keys())
        if k.get('rank') is not None:
            ranks = [k.get('rank')]
        else:
            ranks = k.get('plausible_ranks') or list(range(5))
        if not cols or not ranks:
            return False
        for col in cols:
            for r in ranks:
                if fw.get(col) != r:
                    return False
        return True

    def _pick_safe(self, c, rows):
        fw = c.view.get('fireworks', {})
        own = c.view.get('own_card_knowledge') or []
        best = None
        best_score = -1
        for row in rows:
            a = self._act(row)
            if a.get('action_type') != 'PLAY':
                continue
            idx = int(a.get('card_index', 0))
            if idx >= len(own):
                continue
            k = own[idx]
            if self._safe(k, fw):
                col = k.get('color')
                score = fw.get(col, 0) if col else 0
                if score > best_score:
                    best_score = score
                    best = a
        return best

    def _partner_hint(self, c, rows):
        fw = c.view.get('fireworks', {})
        hand = c.view.get('partner_hand') or []
        pks = c.view.get('partner_card_knowledge') or []
        acts = [self._act(r) for r in rows]
        hints = [a for a in acts if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK')]
        for j, card in enumerate(hand):
            col = card.get('color')
            r = card.get('rank')
            if fw.get(col) != r:
                continue
            pk = pks[j] if j < len(pks) else {}
            if self._safe(pk, fw):
                continue
            need_col = pk.get('color') is None or len(pk.get('plausible_colors') or []) > 1
            need_rank = pk.get('rank') is None or len(pk.get('plausible_ranks') or []) > 1
            if need_col:
                for a in hints:
                    if a.get('action_type') == 'REVEAL_COLOR' and a.get('color') == col:
                        return a
            if need_rank:
                for a in hints:
                    if a.get('action_type') == 'REVEAL_RANK' and a.get('rank') == r:
                        return a
        return None

    def _gain(self, c, a):
        fw = c.view.get('fireworks', {})
        hand = c.view.get('partner_hand') or []
        pks = c.view.get('partner_card_knowledge') or []
        total = 0
        for i, card in enumerate(hand):
            pk = pks[i] if i < len(pks) else {}
            if a.get('action_type') == 'REVEAL_COLOR':
                x = a.get('color')
                pc = pk.get('plausible_colors') or list(fw.keys())
                match = card.get('color') == x
                if match:
                    if x in pc:
                        total += len(pc) - 1
                elif x in pc:
                    total += 1
            else:
                x = a.get('rank')
                pr = pk.get('plausible_ranks') or list(range(5))
                match = card.get('rank') == x
                if match:
                    if x in pr:
                        total += len(pr) - 1
                elif x in pr:
                    total += 1
        return total

    def _pick_hint(self, c, rows):
        best = None
        best_gain = -1
        for row in rows:
            a = self._act(row)
            if a.get('action_type') not in ('REVEAL_COLOR', 'REVEAL_RANK'):
                continue
            g = self._gain(c, a)
            if g > best_gain:
                best_gain = g
                best = a
        return best

    def _pick_discard(self, c, rows):
        fw = c.view.get('fireworks', {})
        own = c.view.get('own_card_knowledge') or []
        best = None
        best_score = -1.0
        best_idx = 10**9
        for row in rows:
            a = self._act(row)
            if a.get('action_type') != 'DISCARD':
                continue
            idx = int(a.get('card_index', 0))
            k = own[idx] if idx < len(own) else {}
            if k.get('color') is not None:
                cols = [k.get('color')]
            else:
                cols = k.get('plausible_colors') or list(fw.keys())
            if k.get('rank') is not None:
                ranks = [k.get('rank')]
            else:
                ranks = k.get('plausible_ranks') or list(range(5))
            total = 0
            useless = 0
            for col in cols:
                for r in ranks:
                    total += 1
                    p = fw.get(col, 0)
                    if p >= 5 or r < p:
                        useless += 1
            score = useless / total if total else 0.0
            if score > best_score or (score == best_score and idx < best_idx):
                best_score = score
                best_idx = idx
                best = a
        return best

    def suggest(self, c, rows):
        if not rows:
            return None
        a = self._pick_safe(c, rows)
        if a is not None:
            return a
        a = self._partner_hint(c, rows)
        if a is not None:
            return a
        has_discard = any(self._act(r).get('action_type') == 'DISCARD' for r in rows)
        if has_discard:
            a = self._pick_discard(c, rows)
            if a is not None:
                return a
        a = self._pick_hint(c, rows)
        if a is not None:
            return a
        return choose_fallback(self.fallback, c, rows)

    def fallback(self, c, rows):
        if not rows:
            return None
        a = self._pick_safe(c, rows)
        if a is not None:
            return a
        a = self._pick_discard(c, rows)
        if a is not None:
            return a
        a = self._pick_hint(c, rows)
        if a is not None:
            return a
        return self._act(rows[0])

    def selftest(self):
        class C:
            pass
        def mk(own, hand, pks, rows, token=8, life=3, fw=None):
            c = C()
            actions = [r['action'] for r in rows]
            c.view = {
                'fireworks': fw or {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
                'information_tokens': token,
                'life_tokens': life,
                'own_card_knowledge': own,
                'partner_hand': hand,
                'partner_card_knowledge': pks,
                'legal_moves': actions,
                'deck_size': 40,
                'discard_pile': [],
                'rank_copies': [3, 2, 2, 2, 1],
                'people': ['P0', 'P1'],
                'round': 1,
                'seat': 'P0'
            }
            c.space = actions
            c.history = []
            return c
        unk = {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        knownR0 = {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
        r1 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}]
        c1 = mk([knownR0], [], [], r1)
        a1 = self.suggest(c1, r1)
        assert a1['action_type'] == 'PLAY' and a1['card_index'] == 0
        r2 = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'REVEAL_COLOR', 'color': 'G', 'target_offset': 1}},
            {'action': {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}}
        ]
        c2 = mk([unk], [{'color': 'G', 'rank': 0}], [unk], r2)
        a2 = self.suggest(c2, r2)
        assert a2['action_type'] in ('REVEAL_COLOR', 'REVEAL_RANK')
        r3 = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'DISCARD', 'card_index': 0}}
        ]
        c3 = mk([unk], [], [], r3, token=7, life=1)
        a3 = self.suggest(c3, r3)
        assert a3['action_type'] == 'DISCARD'
        r4 = [{'action': {'action_type': 'PLAY', 'card_index': 0}}]
        c4 = mk([unk], [], [], r4, token=0, life=1)
        a4 = self.suggest(c4, r4)
        assert a4['action_type'] == 'PLAY'
        return True
