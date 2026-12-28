class Rules(Program):
    def _pairs(self, rows):
        out = []
        for r in rows or []:
            a = r.get('action') if isinstance(r, dict) else None
            if a is None and isinstance(r, dict) and 'action_type' in r:
                a = r
            if isinstance(a, dict):
                out.append((r, a))
        return out

    def _combos(self, k):
        if not isinstance(k, dict):
            return []
        cols = [k.get('color')] if k.get('color') is not None else list(k.get('plausible_colors') or [])
        ranks = [k.get('rank')] if k.get('rank') is not None else list(k.get('plausible_ranks') or [])
        return [(c, r) for c in cols for r in ranks] if cols and ranks else []

    def _safe_play(self, k, fw):
        cs = self._combos(k)
        return bool(cs) and all(fw.get(c, 0) < 5 and fw.get(c, 0) == r for c, r in cs)

    def _dead(self, k, fw):
        cs = self._combos(k)
        return bool(cs) and all(fw.get(c, 0) >= 5 or r < fw.get(c, 0) for c, r in cs)

    def _safe_prob(self, k, fw):
        cs = self._combos(k)
        if not cs:
            return 0.0
        return sum(1 for c, r in cs if fw.get(c, 0) < 5 and fw.get(c, 0) == r) / len(cs)

    def _hint_score(self, a, c):
        hand = c.view.get('partner_hand') or []
        know = c.view.get('partner_card_knowledge') or []
        fw = c.view.get('fireworks') or {}
        typ = a.get('action_type')
        matched = []
        for i, card in enumerate(hand):
            if typ == 'REVEAL_COLOR' and card.get('color') == a.get('color'):
                matched.append(i)
            if typ == 'REVEAL_RANK' and card.get('rank') == a.get('rank'):
                matched.append(i)
        if not matched:
            return -1
        sc = 0
        for i in matched:
            card = hand[i]
            col, rank = card.get('color'), card.get('rank')
            k = know[i] if i < len(know) else {}
            if col in fw and fw[col] < 5 and rank == fw[col]:
                sc += 10
                if typ == 'REVEAL_COLOR':
                    if k.get('rank') is not None or len(k.get('plausible_ranks') or []) == 1:
                        sc += 8
                else:
                    if k.get('color') is not None or len(k.get('plausible_colors') or []) == 1:
                        sc += 8
            else:
                sc -= 3
        if len(matched) == 1:
            sc += 5
        return sc

    def fallback(self, c, rows):
        acts = []
        for r in rows or []:
            a = r.get('action') if isinstance(r, dict) and 'action' in r else r
            if isinstance(a, dict):
                acts.append(a)
        for typ in ('DISCARD', 'REVEAL_COLOR', 'REVEAL_RANK', 'PLAY'):
            for a in acts:
                if a.get('action_type') == typ:
                    return a
        return acts[0] if acts else None

    def suggest(self, c, rows):
        pairs = self._pairs(rows)
        if not pairs:
            return None
        fw = c.view.get('fireworks') or {}
        own = c.view.get('own_card_knowledge') or []
        def ownk(idx):
            return own[idx] if isinstance(idx, int) and 0 <= idx < len(own) else {}
        for r, a in pairs:
            if a.get('action_type') == 'PLAY' and self._safe_play(ownk(a.get('card_index')), fw):
                return a
        best, best_score = None, 0
        for r, a in pairs:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                sc = self._hint_score(a, c)
                if sc > best_score:
                    best, best_score = a, sc
        if best is not None and best_score >= 18:
            return best
        disc = [(r, a) for r, a in pairs if a.get('action_type') == 'DISCARD']
        if disc:
            for r, a in disc:
                if self._dead(ownk(a.get('card_index')), fw):
                    return a
            return min(disc, key=lambda p: self._safe_prob(ownk(p[1].get('card_index')), fw))[1]
        life = c.view.get('life_tokens', 3)
        if life > 1:
            for r, a in pairs:
                if a.get('action_type') == 'PLAY' and self._safe_prob(ownk(a.get('card_index')), fw) >= 0.75:
                    return a
        remaining = []
        for r, a in pairs:
            if a.get('action_type') == 'PLAY' and life <= 1:
                continue
            remaining.append(r)
        if not remaining:
            remaining = [r for r, a in pairs]
        return choose_fallback(self.fallback, c, remaining)
