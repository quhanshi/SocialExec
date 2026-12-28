class Rules(Program):
    COLORS = ('R','Y','G','W','B')

    def _get_view(self, c):
        v = getattr(c, 'view', None)
        return v if isinstance(v, dict) else {}

    def _row_action(self, row):
        if isinstance(row, dict):
            if 'action' in row:
                return row['action']
            if 'action_type' in row:
                return row
            return None
        a = getattr(row, 'action', None)
        return a if a is not None else row

    def _actions_from_rows(self, c, rows):
        acts = []
        if rows:
            for row in rows:
                a = self._row_action(row)
                if isinstance(a, dict) and a.get('action_type'):
                    acts.append(a)
        if not acts:
            view = self._get_view(c)
            lm = view.get('legal_moves')
            if not lm:
                space = getattr(c, 'space', None)
                if isinstance(space, list):
                    lm = space
                elif isinstance(space, dict):
                    lm = space.get('legal_moves')
            if lm:
                for a in lm:
                    if isinstance(a, dict) and a.get('action_type'):
                        acts.append(a)
        return acts

    def _knowledge_sets(self, k):
        if not isinstance(k, dict):
            return list(self.COLORS), [0,1,2,3,4]
        col = k.get('color')
        if col is not None:
            cols = [col]
        else:
            cols = list(k.get('plausible_colors') or self.COLORS)
        rk = k.get('rank')
        if rk is not None:
            ranks = [rk]
        else:
            ranks = list(k.get('plausible_ranks') or [0,1,2,3,4])
        return cols, ranks

    def _is_safe_play(self, k, fireworks):
        cols, ranks = self._knowledge_sets(k)
        if not cols or not ranks:
            return False
        for col in cols:
            fw = fireworks.get(col, 0)
            if fw >= 5:
                return False
            for r in ranks:
                if r != fw:
                    return False
        return True

    def _play_safety_prob(self, k, fireworks):
        cols, ranks = self._knowledge_sets(k)
        total = len(cols) * len(ranks)
        if total == 0:
            return 0.0, 1
        safe = 0
        for col in cols:
            fw = fireworks.get(col, 0)
            if fw >= 5:
                continue
            for r in ranks:
                if r == fw:
                    safe += 1
        return safe / total, total

    def _is_safe_discard(self, k, fireworks):
        cols, ranks = self._knowledge_sets(k)
        if not cols or not ranks:
            return False
        for col in cols:
            fw = fireworks.get(col, 0)
            for r in ranks:
                if fw < 5 and fw <= r:
                    return False
        return True

    def _useful_prob(self, k, fireworks):
        cols, ranks = self._knowledge_sets(k)
        total = len(cols) * len(ranks)
        if total == 0:
            return 1.0, 1
        useful = 0
        for col in cols:
            fw = fireworks.get(col, 0)
            if fw >= 5:
                continue
            for r in ranks:
                if r >= fw:
                    useful += 1
        return useful / total, total

    def _partner_safe_count(self, partner_k, fireworks):
        cnt = 0
        for k in partner_k or []:
            if self._is_safe_play(k, fireworks):
                cnt += 1
        return cnt

    def _simulate_hint(self, view, hint):
        partner_k = view.get('partner_card_knowledge') or []
        partner_hand = view.get('partner_hand') or []
        fireworks = view.get('fireworks') or {}
        before = self._partner_safe_count(partner_k, fireworks)
        typ = hint.get('action_type')
        new_k = []
        if typ == 'REVEAL_COLOR':
            c = hint.get('color')
            for j, k in enumerate(partner_k):
                card = partner_hand[j] if j < len(partner_hand) else {}
                nk = dict(k) if isinstance(k, dict) else {}
                cols = list(nk.get('plausible_colors') or self.COLORS)
                if card.get('color') == c:
                    nk['color'] = c
                    nk['plausible_colors'] = [c]
                else:
                    nk['plausible_colors'] = [x for x in cols if x != c]
                    if nk.get('color') == c:
                        nk['color'] = None
                new_k.append(nk)
        elif typ == 'REVEAL_RANK':
            r = hint.get('rank')
            for j, k in enumerate(partner_k):
                card = partner_hand[j] if j < len(partner_hand) else {}
                nk = dict(k) if isinstance(k, dict) else {}
                ranks = list(nk.get('plausible_ranks') or [0,1,2,3,4])
                if card.get('rank') == r:
                    nk['rank'] = r
                    nk['plausible_ranks'] = [r]
                else:
                    nk['plausible_ranks'] = [x for x in ranks if x != r]
                    if nk.get('rank') == r:
                        nk['rank'] = None
                new_k.append(nk)
        else:
            return 0, before
        after = self._partner_safe_count(new_k, fireworks)
        return after - before, after

    def fallback(self, c, rows):
        acts = self._actions_from_rows(c, rows)
        if not acts:
            return None
        view = self._get_view(c)
        fireworks = view.get('fireworks') or {}
        own_k = view.get('own_card_knowledge') or []

        discards = [a for a in acts if a.get('action_type') == 'DISCARD']
        if discards:
            best = None
            best_key = None
            for a in discards:
                idx = a.get('card_index')
                k = own_k[idx] if isinstance(idx, int) and 0 <= idx < len(own_k) else None
                p, total = self._useful_prob(k, fireworks) if k is not None else (1.0, 1)
                key = (p, -total, -(idx if isinstance(idx, int) else 0))
                if best_key is None or key < best_key:
                    best_key = key
                    best = a
            return best

        hints = [a for a in acts if a.get('action_type') in ('REVEAL_COLOR','REVEAL_RANK')]
        if hints:
            best = None
            best_score = None
            for a in hints:
                delta, _ = self._simulate_hint(view, a)
                if best_score is None or delta > best_score:
                    best_score = delta
                    best = a
            return best

        plays = [a for a in acts if a.get('action_type') == 'PLAY']
        if plays:
            best = None
            best_key = None
            for a in plays:
                idx = a.get('card_index')
                k = own_k[idx] if isinstance(idx, int) and 0 <= idx < len(own_k) else None
                prob, total = self._play_safety_prob(k, fireworks) if k is not None else (0.0, 1)
                key = (-prob, total, idx if isinstance(idx, int) else 0)
                if best_key is None or key < best_key:
                    best_key = key
                    best = a
            return best

        return acts[0]

    def suggest(self, c, rows):
        acts = self._actions_from_rows(c, rows)
        if not acts:
            return None
        view = self._get_view(c)
        fireworks = view.get('fireworks') or {}
        own_k = view.get('own_card_knowledge') or []

        safe_plays = []
        for a in acts:
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                k = own_k[idx] if isinstance(idx, int) and 0 <= idx < len(own_k) else None
                if k is not None and self._is_safe_play(k, fireworks):
                    cols, ranks = self._knowledge_sets(k)
                    total = len(cols) * len(ranks)
                    done = 0
                    if len(cols) == 1 and len(ranks) == 1:
                        col = cols[0]
                        r = ranks[0]
                        if fireworks.get(col, 0) == 4 and r == 4:
                            done = 1
                    safe_plays.append((done, total, idx, a))
        if safe_plays:
            safe_plays.sort(key=lambda x: (-x[0], x[1], x[2]))
            return safe_plays[0][3]

        safe_discards = []
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                k = own_k[idx] if isinstance(idx, int) and 0 <= idx < len(own_k) else None
                if k is not None and self._is_safe_discard(k, fireworks):
                    cols, ranks = self._knowledge_sets(k)
                    total = len(cols) * len(ranks)
                    safe_discards.append((total, idx, a))
        if safe_discards:
            safe_discards.sort(key=lambda x: (x[0], x[1]))
            return safe_discards[0][2]

        if (view.get('information_tokens') or 0) >= 1:
            best_hint = None
            best_delta = 0
            for a in acts:
                if a.get('action_type') in ('REVEAL_COLOR','REVEAL_RANK'):
                    delta, _ = self._simulate_hint(view, a)
                    if delta > best_delta:
                        best_delta = delta
                        best_hint = a
            if best_hint is not None:
                return best_hint

        remaining = [{'action': a} for a in acts]
        try:
            return self.choose_fallback(self.fallback, c, remaining)
        except Exception:
            return self.fallback(c, remaining)
