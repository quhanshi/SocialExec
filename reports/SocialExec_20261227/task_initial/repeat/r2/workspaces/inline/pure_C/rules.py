class Rules(Program):
    def _acts(self, c, rows):
        acts = []
        if rows:
            for r in rows:
                if isinstance(r, dict):
                    a = r.get('action')
                    if isinstance(a, dict):
                        acts.append(a)
                    elif 'action_type' in r:
                        acts.append(r)
        if not acts:
            for a in (c.view.get('legal_moves') or []):
                if isinstance(a, dict):
                    acts.append(a)
        return acts

    def _ksets(self, k):
        colors = list(k.get('plausible_colors') or [])
        ranks = list(k.get('plausible_ranks') or [])
        if k.get('color') is not None:
            colors = [k['color']]
        if k.get('rank') is not None:
            ranks = [k['rank']]
        return colors, ranks

    def _safe_play_indices(self, view):
        fw = view.get('fireworks') or {}
        klist = view.get('own_card_knowledge') or []
        out = set()
        for i, k in enumerate(klist):
            colors, ranks = self._ksets(k)
            if not colors or not ranks:
                continue
            ok = True
            for col in colors:
                for r in ranks:
                    if r >= 5 or fw.get(col, 0) != r:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                out.add(i)
        return out

    def _safe_discard_indices(self, view):
        fw = view.get('fireworks') or {}
        klist = view.get('own_card_knowledge') or []
        out = set()
        for i, k in enumerate(klist):
            colors, ranks = self._ksets(k)
            if not colors or not ranks:
                continue
            ok = True
            for col in colors:
                for r in ranks:
                    if fw.get(col, 0) < 5 and r >= fw.get(col, 0):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                out.add(i)
        return out

    def _play_prob(self, view, idx):
        klist = view.get('own_card_knowledge') or []
        if idx is None or idx < 0 or idx >= len(klist):
            return 0.0
        fw = view.get('fireworks') or {}
        colors, ranks = self._ksets(klist[idx])
        total = 0
        good = 0
        for col in colors:
            for r in ranks:
                total += 1
                if r < 5 and fw.get(col, 0) == r:
                    good += 1
        return float(good) / float(total) if total else 0.0

    def _discard_risk(self, view, idx):
        klist = view.get('own_card_knowledge') or []
        if idx is None or idx < 0 or idx >= len(klist):
            return 1.0
        fw = view.get('fireworks') or {}
        colors, ranks = self._ksets(klist[idx])
        total = 0
        useful = 0
        for col in colors:
            for r in ranks:
                total += 1
                if fw.get(col, 0) < 5 and r >= fw.get(col, 0):
                    useful += 1
        return float(useful) / float(total) if total else 1.0

    def _hint_safe_slots(self, view, attr, value):
        if value is None:
            return []
        fw = view.get('fireworks') or {}
        hand = view.get('partner_hand') or []
        klist = view.get('partner_card_knowledge') or []
        n = min(len(hand), len(klist))
        safe = []
        for i in range(n):
            card = hand[i]
            if not isinstance(card, dict):
                continue
            colors, ranks = self._ksets(klist[i])
            colors = set(colors)
            ranks = set(ranks)
            if not colors or not ranks:
                continue
            matches = (card.get(attr) == value)
            if matches:
                if attr == 'color':
                    colors &= {value}
                else:
                    ranks &= {value}
            else:
                if attr == 'color':
                    colors.discard(value)
                else:
                    ranks.discard(value)
            if not colors or not ranks:
                continue
            ok = True
            for col in colors:
                for r in ranks:
                    if r >= 5 or fw.get(col, 0) != r:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                safe.append(i)
        return safe

    def _hint_score(self, view, attr, value):
        tokens = view.get('information_tokens', 0)
        if tokens <= 0 or value is None:
            return -1000
        hand = view.get('partner_hand') or []
        matched = 0
        for card in hand:
            if isinstance(card, dict) and card.get(attr) == value:
                matched += 1
        safe = self._hint_safe_slots(view, attr, value)
        if safe:
            return 600 + 150 * len(safe) + 5 * matched
        return 200 - (50 if tokens <= 1 else 0)

    def _score(self, action, c, safe_play, safe_discard):
        view = c.view
        t = action.get('action_type')
        fw = view.get('fireworks') or {}
        lives = view.get('life_tokens', 0)
        tokens = view.get('information_tokens', 0)
        if t == 'PLAY':
            idx = action.get('card_index')
            if idx in safe_play:
                klist = view.get('own_card_knowledge') or []
                bonus = 0
                if isinstance(idx, int) and 0 <= idx < len(klist):
                    colors, ranks = self._ksets(klist[idx])
                    if len(colors) == 1:
                        col = colors[0]
                        if fw.get(col, 0) + 1 >= 5:
                            bonus = 100
                return 1000 + bonus
            prob = self._play_prob(view, idx)
            if lives <= 1:
                return 20.0 * prob - 100.0
            return 200.0 * prob - 20.0
        if t == 'DISCARD':
            idx = action.get('card_index')
            if idx in safe_discard:
                return 500 + (20 if tokens < 8 else 0)
            risk = self._discard_risk(view, idx)
            return 100.0 - 100.0 * risk
        if t == 'REVEAL_COLOR':
            return self._hint_score(view, 'color', action.get('color'))
        if t == 'REVEAL_RANK':
            return self._hint_score(view, 'rank', action.get('rank'))
        return 0

    def fallback(self, c, rows):
        for r in rows or []:
            if isinstance(r, dict):
                a = r.get('action')
                if isinstance(a, dict):
                    return a
                if 'action_type' in r:
                    return r
        return None

    def _choose(self, c, remaining):
        if hasattr(self, 'choose_fallback'):
            try:
                return self.choose_fallback(self.fallback, c, remaining)
            except Exception:
                pass
        return self.fallback(c, remaining)

    def suggest(self, c, rows):
        acts = self._acts(c, rows)
        if not acts:
            return None
        safe_play = self._safe_play_indices(c.view)
        safe_discard = self._safe_discard_indices(c.view)
        scored = []
        for a in acts:
            scored.append((self._score(a, c, safe_play, safe_discard), a))
        best_score = max(sc for sc, a in scored)
        best_actions = [a for sc, a in scored if sc == best_score]
        if len(best_actions) == 1:
            return best_actions[0]
        remaining = [{'action': a} for a in best_actions]
        return self._choose(c, remaining)

    def selftest(self):
        class C:
            pass

        # 1. 安全出牌优先
        c = C()
        c.view = {
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 8,
            'life_tokens': 3,
            'own_card_knowledge': [
                {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
            ],
            'partner_hand': [],
            'partner_card_knowledge': [],
            'legal_moves': [],
        }
        rows = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'DISCARD', 'card_index': 0}},
        ]
        assert self.suggest(c, rows) == rows[0]['action']

        # 2. 无安全出牌时，有效提示优先于风险出牌
        c2 = C()
        c2.view = {
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 8,
            'life_tokens': 3,
            'own_card_knowledge': [
                {'color': 'Y', 'rank': 1, 'plausible_colors': ['Y'], 'plausible_ranks': [1]}
            ],
            'partner_hand': [{'color': 'R', 'rank': 0}],
            'partner_card_knowledge': [
                {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0]}
            ],
            'legal_moves': [],
        }
        rows2 = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}},
        ]
        assert self.suggest(c2, rows2) == rows2[1]['action']

        # 3. 安全弃牌
        c3 = C()
        c3.view = {
            'fireworks': {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 8,
            'life_tokens': 3,
            'own_card_knowledge': [
                {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
            ],
            'partner_hand': [],
            'partner_card_knowledge': [],
            'legal_moves': [],
        }
        rows3 = [
            {'action': {'action_type': 'DISCARD', 'card_index': 0}},
        ]
        assert self.suggest(c3, rows3) == rows3[0]['action']

        # 4. 空候选边界
        assert self.suggest(c3, []) is None

        return True
