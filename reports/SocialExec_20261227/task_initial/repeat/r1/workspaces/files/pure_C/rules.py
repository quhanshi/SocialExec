class Rules(Program):
    def _get(self, obj, key, default=None):
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    def _det_color(self, k):
        c = self._get(k, 'color')
        if c is not None:
            return c
        cols = self._get(k, 'plausible_colors') or []
        if len(cols) == 1:
            return cols[0]
        return None

    def _det_rank(self, k):
        r = self._get(k, 'rank')
        if r is not None:
            return r
        rs = self._get(k, 'plausible_ranks') or []
        if len(rs) == 1:
            return rs[0]
        return None

    def _possible(self, k):
        c = self._get(k, 'color')
        cols = [c] if c is not None else (self._get(k, 'plausible_colors') or [])
        r = self._get(k, 'rank')
        rs = [r] if r is not None else (self._get(k, 'plausible_ranks') or [])
        return cols, rs

    def _is_safe_play(self, k, fw):
        c = self._det_color(k)
        r = self._det_rank(k)
        if c is not None and r is not None:
            return fw.get(c, 5) == r and fw.get(c, 5) < 5
        cols, rs = self._possible(k)
        if not cols or not rs:
            return False
        if c is not None:
            return all(fw.get(c, 5) == x and fw.get(c, 5) < 5 for x in rs)
        if r is not None:
            return all(fw.get(x, 5) == r and fw.get(x, 5) < 5 for x in cols)
        for x in cols:
            for y in rs:
                if not (fw.get(x, 5) == y and fw.get(x, 5) < 5):
                    return False
        return True

    def _play_priority(self, k, fw):
        c = self._det_color(k)
        if c is None:
            return 0
        v = fw.get(c, 5)
        return v * 10 + (100 if v == 4 else 0)

    def _simulate_hint(self, pk, hand, htype, value, fw):
        out = []
        for i, k in enumerate(pk):
            c = self._get(k, 'color')
            r = self._get(k, 'rank')
            cols = list(self._get(k, 'plausible_colors') or [])
            rs = list(self._get(k, 'plausible_ranks') or [])
            card = hand[i] if i < len(hand) else None
            if htype == 'color':
                if card is not None and self._get(card, 'color') == value:
                    c = value
                    cols = [value]
                else:
                    if value in cols:
                        cols.remove(value)
                    if c is None and len(cols) == 1:
                        c = cols[0]
            else:
                if card is not None and self._get(card, 'rank') == value:
                    r = value
                    rs = [value]
                else:
                    if value in rs:
                        rs.remove(value)
                    if r is None and len(rs) == 1:
                        r = rs[0]
            out.append({'color': c, 'rank': r, 'plausible_colors': cols, 'plausible_ranks': rs})
        return out

    def _playable_count(self, pk, fw):
        n = 0
        for k in pk:
            c = self._det_color(k)
            r = self._det_rank(k)
            if c is not None and r is not None and fw.get(c, 5) == r and fw.get(c, 5) < 5:
                n += 1
        return n

    def _hint_info(self, action, pk, hand, fw):
        atype = self._get(action, 'action_type')
        if atype == 'REVEAL_COLOR':
            htype = 'color'
            value = self._get(action, 'color')
        elif atype == 'REVEAL_RANK':
            htype = 'rank'
            value = self._get(action, 'rank')
        else:
            return None
        before = self._playable_count(pk, fw)
        nk = self._simulate_hint(pk, hand, htype, value, fw)
        after = self._playable_count(nk, fw)
        matched = 0
        for card in hand:
            cc = self._get(card, 'color')
            rr = self._get(card, 'rank')
            if htype == 'color' and cc == value:
                matched += 1
            elif htype == 'rank' and rr == value:
                matched += 1
        progress = 0
        for i, card in enumerate(hand):
            cc = self._get(card, 'color')
            rr = self._get(card, 'rank')
            if cc is not None and rr is not None and fw.get(cc, 5) == rr and fw.get(cc, 5) < 5:
                k0 = pk[i] if i < len(pk) else {}
                k1 = nk[i] if i < len(nk) else {}
                b = (1 if self._det_color(k0) is not None else 0) + (1 if self._det_rank(k0) is not None else 0)
                a = (1 if self._det_color(k1) is not None else 0) + (1 if self._det_rank(k1) is not None else 0)
                progress += max(0, a - b)
        newp = after - before
        score = newp * 100 + progress * 10 - matched * 0.1
        return score, newp

    def _discard_score(self, k, fw):
        cols, rs = self._possible(k)
        if not cols or not rs:
            return 0
        total = 0
        current = 0
        future = 0
        useless = 0
        for c in cols:
            fc = fw.get(c, 5)
            for r in rs:
                total += 1
                if fc >= 5 or r < fc:
                    useless += 1
                elif r == fc:
                    current += 1
                else:
                    future += 1
        if total == 0:
            return 0
        return 100.0 * current / total + 10.0 * future / total - 20.0 * useless / total

    def _risk_score(self, k, fw):
        cols, rs = self._possible(k)
        if not cols or not rs:
            return 0.0
        total = len(cols) * len(rs)
        good = 0
        for c in cols:
            fc = fw.get(c, 5)
            if fc < 5:
                for r in rs:
                    if r == fc:
                        good += 1
        return good / total

    def fallback(self, c, rows):
        if not rows:
            return None
        row = rows[0]
        return self._get(row, 'action', row)

    def choose_fallback(self, chooser, c, rows):
        return chooser(c, rows)

    def suggest(self, c, rows):
        if not rows:
            return None
        view = c.view
        fw = self._get(view, 'fireworks', {}) or {}
        own_k = self._get(view, 'own_card_knowledge', []) or []
        pk = self._get(view, 'partner_card_knowledge', []) or []
        hand = self._get(view, 'partner_hand', []) or []
        tokens = self._get(view, 'information_tokens', 0) or 0
        plays = []
        discards = []
        hints = []
        for row in rows:
            action = self._get(row, 'action', None)
            if action is None:
                action = row
            atype = self._get(action, 'action_type')
            if atype == 'PLAY':
                plays.append((row, action))
            elif atype == 'DISCARD':
                discards.append((row, action))
            elif atype in ('REVEAL_COLOR', 'REVEAL_RANK'):
                hints.append((row, action))
        best_play = None
        best_ps = -1
        for row, action in plays:
            idx = self._get(action, 'card_index')
            if idx is not None and 0 <= idx < len(own_k):
                k = own_k[idx]
                if self._is_safe_play(k, fw):
                    sc = self._play_priority(k, fw)
                    if sc > best_ps:
                        best_ps = sc
                        best_play = action
        if best_play is not None:
            return best_play
        hint_ranked = []
        for row, action in hints:
            info = self._hint_info(action, pk, hand, fw)
            if info is not None:
                sc, newp = info
                hint_ranked.append((sc, newp, row, action))
        hint_ranked.sort(key=lambda x: -x[0])
        if hint_ranked and hint_ranked[0][1] > 0:
            return hint_ranked[0][3]
        if tokens >= 8 and hint_ranked:
            return hint_ranked[0][3]
        if discards:
            ranked = []
            for row, action in discards:
                idx = self._get(action, 'card_index')
                k = own_k[idx] if idx is not None and 0 <= idx < len(own_k) else {}
                ranked.append((self._discard_score(k, fw), row, action))
            ranked.sort(key=lambda x: x[0])
            remaining = [x[1] for x in ranked]
            return self.choose_fallback(self.fallback, c, remaining)
        if hint_ranked:
            remaining = [x[2] for x in hint_ranked]
            return self.choose_fallback(self.fallback, c, remaining)
        if plays:
            ranked = []
            for row, action in plays:
                idx = self._get(action, 'card_index')
                k = own_k[idx] if idx is not None and 0 <= idx < len(own_k) else {}
                ranked.append((self._risk_score(k, fw), row, action))
            ranked.sort(key=lambda x: -x[0])
            remaining = [x[1] for x in ranked]
            return self.choose_fallback(self.fallback, c, remaining)
        return self._get(rows[0], 'action', rows[0])