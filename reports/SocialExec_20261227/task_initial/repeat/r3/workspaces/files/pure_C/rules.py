class Rules(Program):
    def _get(self, obj, key, default=None):
        if obj is None:
            return default
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    def _view(self, c):
        v = self._get(c, 'view', None)
        return v if v is not None else c

    def _row_action(self, row):
        if isinstance(row, dict):
            return row.get('action', row)
        return row

    def _action_type(self, a):
        t = self._get(a, 'action_type', '')
        return str(t).upper()

    def _action_key(self, a):
        return (
            self._action_type(a),
            self._get(a, 'card_index', None),
            self._get(a, 'color', None),
            self._get(a, 'rank', None),
            self._get(a, 'target_offset', None),
        )

    def _extract_actions(self, c, rows):
        acts = []
        if rows:
            for row in rows:
                a = self._row_action(row)
                if a is not None:
                    acts.append(a)
        if not acts:
            v = self._view(c)
            lm = self._get(v, 'legal_moves', None)
            if lm:
                acts = list(lm)
        seen = set()
        out = []
        for a in acts:
            k = self._action_key(a)
            if k not in seen:
                seen.add(k)
                out.append(a)
        return out

    def _possible_colors(self, k):
        col = self._get(k, 'color', None)
        if col is not None:
            return [col]
        pc = self._get(k, 'plausible_colors', None)
        if pc is None:
            return []
        return list(pc)

    def _possible_ranks(self, k):
        r = self._get(k, 'rank', None)
        if r is not None:
            return [r]
        pr = self._get(k, 'plausible_ranks', None)
        if pr is None:
            return []
        return list(pr)

    def _safe_from_knowledge(self, v, k):
        colors = self._possible_colors(k)
        ranks = self._possible_ranks(k)
        if not colors or not ranks:
            return False
        fw = self._get(v, 'fireworks', {}) or {}
        for col in colors:
            need = fw.get(col, 0)
            for r in ranks:
                if r != need:
                    return False
        return True

    def _safe_play(self, v, idx):
        klist = self._get(v, 'own_card_knowledge', []) or []
        if idx is None or idx < 0 or idx >= len(klist):
            return False
        return self._safe_from_knowledge(v, klist[idx])

    def _safe_discard(self, v, idx):
        klist = self._get(v, 'own_card_knowledge', []) or []
        if idx is None or idx < 0 or idx >= len(klist):
            return False
        k = klist[idx]
        colors = self._possible_colors(k)
        ranks = self._possible_ranks(k)
        if not colors or not ranks:
            return False
        fw = self._get(v, 'fireworks', {}) or {}
        for col in colors:
            need = fw.get(col, 0)
            for r in ranks:
                if need != 5 and not (r < need):
                    return False
        return True

    def _play_score(self, v, idx):
        klist = self._get(v, 'own_card_knowledge', []) or []
        if idx is None or idx < 0 or idx >= len(klist):
            return 0
        k = klist[idx]
        colors = self._possible_colors(k)
        fw = self._get(v, 'fireworks', {}) or {}
        if len(colors) == 1:
            col = colors[0]
            score = fw.get(col, 0)
            if fw.get(col, 0) == 4:
                score += 100
            return score
        return 0

    def _apply_hint(self, k, action, card):
        typ = self._action_type(action)
        newk = dict(k) if isinstance(k, dict) else {}
        if typ == 'REVEAL_COLOR':
            col = self._get(action, 'color', None)
            if col is not None:
                if self._get(card, 'color', None) == col:
                    newk['color'] = col
                    newk['plausible_colors'] = [col]
                else:
                    if self._get(newk, 'color', None) is None:
                        pc = newk.get('plausible_colors')
                        if pc is None:
                            pc = ['R', 'Y', 'G', 'W', 'B']
                        pc = [x for x in pc if x != col]
                        newk['plausible_colors'] = pc
        elif typ == 'REVEAL_RANK':
            r = self._get(action, 'rank', None)
            if r is not None:
                if self._get(card, 'rank', None) == r:
                    newk['rank'] = r
                    newk['plausible_ranks'] = [r]
                else:
                    if self._get(newk, 'rank', None) is None:
                        pr = newk.get('plausible_ranks')
                        if pr is None:
                            pr = [0, 1, 2, 3, 4]
                        pr = [x for x in pr if x != r]
                        newk['plausible_ranks'] = pr
        return newk

    def _hint_unlocks(self, v, action):
        hand = self._get(v, 'partner_hand', []) or []
        klist = self._get(v, 'partner_card_knowledge', []) or []
        if not hand or not klist:
            return 0
        n = 0
        m = min(len(hand), len(klist))
        for i in range(m):
            before = self._safe_from_knowledge(v, klist[i])
            newk = self._apply_hint(klist[i], action, hand[i])
            after = self._safe_from_knowledge(v, newk)
            if after and not before:
                n += 1
        return n

    def _choose_fallback(self, c, rows):
        if not rows:
            return None
        cf = getattr(self, 'choose_fallback', None)
        if cf is not None:
            try:
                res = cf(self.fallback, c, rows)
                if res is not None:
                    return res
            except Exception:
                pass
        return self.fallback(c, rows)

    def fallback(self, c, rows):
        if not rows:
            return None
        for row in rows:
            a = self._row_action(row)
            if a is not None:
                return a
        return None

    def suggest(self, c, rows):
        v = self._view(c)
        actions = self._extract_actions(c, rows)
        if not actions:
            return None

        safe_plays = []
        for a in actions:
            if self._action_type(a) == 'PLAY':
                idx = self._get(a, 'card_index', None)
                if idx is not None and self._safe_play(v, idx):
                    safe_plays.append((self._play_score(v, idx), a))
        if safe_plays:
            safe_plays.sort(key=lambda x: x[0], reverse=True)
            return safe_plays[0][1]

        tokens = self._get(v, 'information_tokens', 0) or 0
        if tokens > 0:
            hints = []
            for a in actions:
                typ = self._action_type(a)
                if typ in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    n = self._hint_unlocks(v, a)
                    if n > 0:
                        hints.append((n, a))
            if hints:
                hints.sort(key=lambda x: x[0], reverse=True)
                return hints[0][1]

        safe_discards = []
        for a in actions:
            if self._action_type(a) == 'DISCARD':
                idx = self._get(a, 'card_index', None)
                if idx is not None and self._safe_discard(v, idx):
                    safe_discards.append(a)
        if safe_discards:
            return safe_discards[0]

        life = self._get(v, 'life_tokens', 3) or 0
        discards = [a for a in actions if self._action_type(a) == 'DISCARD']
        hints = [a for a in actions if self._action_type(a) in ('REVEAL_COLOR', 'REVEAL_RANK')]
        plays = [a for a in actions if self._action_type(a) == 'PLAY']
        if life <= 1:
            remaining = discards + hints + plays
        else:
            remaining = discards + hints + plays
        if not remaining:
            remaining = actions
        wrapped = [{'action': a} for a in remaining]
        return self._choose_fallback(c, wrapped)
