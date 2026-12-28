class Rules(Program):
    def _possible(self, k):
        col = k.get('color')
        cols = [col] if col else (k.get('plausible_colors') or [])
        rk = k.get('rank')
        ranks = [rk] if rk is not None else (k.get('plausible_ranks') or [])
        return cols, ranks

    def _safe(self, c, i):
        k = c.view['own_card_knowledge'][i]
        cols, ranks = self._possible(k)
        fw = c.view['fireworks']
        if not cols or not ranks:
            return False
        return all(r == fw.get(col, -1) for col in cols for r in ranks)

    def _prob(self, c, i):
        k = c.view['own_card_knowledge'][i]
        cols, ranks = self._possible(k)
        fw = c.view['fireworks']
        tot = len(cols) * len(ranks)
        if not tot:
            return 0.0
        good = sum(1 for col in cols for r in ranks if r == fw.get(col, -1))
        return good / tot

    def _hint_score(self, c, a):
        fw = c.view['fireworks']
        ph = c.view['partner_hand']
        pk = c.view['partner_card_knowledge']
        t = a['action_type']
        score = 0
        for i, card in enumerate(ph):
            if t == 'REVEAL_COLOR':
                if card['color'] != a['color']:
                    continue
                known = i < len(pk) and pk[i].get('color') is not None
            else:
                if card['rank'] != a['rank']:
                    continue
                known = i < len(pk) and pk[i].get('rank') is not None
            if not known:
                score += 5
            if card['rank'] == fw.get(card['color'], -1) and not known:
                score += 15
        return score

    def _score(self, c, a):
        t = a['action_type']
        if t == 'PLAY':
            i = a['card_index']
            p = self._prob(c, i)
            s = 100 + 200 * p
            if self._safe(c, i):
                s += 500
            s -= (3 - c.view.get('life_tokens', 3)) * 50 * (1 - p)
            return s
        if t == 'DISCARD':
            i = a['card_index']
            s = 60 + (8 - c.view.get('information_tokens', 8)) * 5
            k = c.view['own_card_knowledge'][i]
            cols, ranks = self._possible(k)
            s += min(20, max(1, len(cols) * len(ranks)))
            s -= 30 * self._prob(c, i)
            return s
        if t in ('REVEAL_COLOR', 'REVEAL_RANK'):
            s = 40 + self._hint_score(c, a)
            s -= max(0, 3 - c.view.get('information_tokens', 8)) * 10
            return s
        return 0

    def fallback(self, c, rows):
        return max(rows, key=lambda r: self._score(c, r['action']))['action']

    def suggest(self, c, rows):
        if not rows:
            return None
        for r in rows:
            a = r['action']
            if a.get('action_type') == 'PLAY' and self._safe(c, a['card_index']):
                return a
        if c.view.get('information_tokens', 0) > 0:
            best = None
            bs = -1
            for r in rows:
                a = r['action']
                if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    s = self._hint_score(c, a)
                    if s > bs:
                        bs = s
                        best = a
            if best is not None and bs >= 15:
                return best
        scored = [(self._score(c, r['action']), r) for r in rows]
        mx = max(s for s, _ in scored)
        rem = [r for s, r in scored if s >= mx - 10]
        if not rem:
            rem = rows
        return choose_fallback(self.fallback, c, rem)
