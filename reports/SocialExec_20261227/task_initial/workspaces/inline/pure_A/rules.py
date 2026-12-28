class Rules(Program):
    def _action_of(self, row):
        if isinstance(row, dict):
            if isinstance(row.get('action'), dict):
                return row['action']
            if 'action_type' in row:
                return row
        return None

    def _rows_actions(self, rows):
        out = []
        if not rows:
            return out
        for row in rows:
            act = self._action_of(row)
            if isinstance(act, dict):
                out.append((row, act))
        return out

    def _plausible_colors(self, k):
        if k is None:
            return []
        c = k.get('color')
        if c is not None:
            return [c]
        return list(k.get('plausible_colors') or [])

    def _plausible_ranks(self, k):
        if k is None:
            return []
        r = k.get('rank')
        if r is not None:
            return [r]
        return list(k.get('plausible_ranks') or [])

    def _candidate_pairs(self, k, view):
        colors = self._plausible_colors(k)
        ranks = self._plausible_ranks(k)
        if not colors or not ranks:
            return []
        return [(c, r) for c in colors for r in ranks]

    def _is_safe_pair(self, c, r, fw):
        cur = fw.get(c, 0)
        return cur < 5 and r == cur

    def _is_useless_pair(self, c, r, fw):
        cur = fw.get(c, 0)
        return cur >= 5 or r < cur

    def _card_stats(self, k, view):
        fw = view.get('fireworks') or {}
        pairs = self._candidate_pairs(k, view)
        if not pairs:
            return False, False, 0.0, 0.0
        safe_n = 0
        useless_n = 0
        for c, r in pairs:
            if self._is_safe_pair(c, r, fw):
                safe_n += 1
            if self._is_useless_pair(c, r, fw):
                useless_n += 1
        n = len(pairs)
        safe_all = (safe_n == n)
        useless_all = (useless_n == n)
        return safe_all, useless_all, safe_n / float(n), useless_n / float(n)

    def _kp_colors(self, kp, view):
        if kp is None:
            return list((view.get('fireworks') or {}).keys())
        c = kp.get('color')
        if c is not None:
            return [c]
        pc = kp.get('plausible_colors')
        if pc:
            return list(pc)
        return list((view.get('fireworks') or {}).keys())

    def _kp_ranks(self, kp):
        if kp is None:
            return [0, 1, 2, 3, 4]
        r = kp.get('rank')
        if r is not None:
            return [r]
        pr = kp.get('plausible_ranks')
        if pr:
            return list(pr)
        return [0, 1, 2, 3, 4]

    def _is_determined_playable(self, colors, ranks, fw):
        if len(colors) != 1 or len(ranks) != 1:
            return False
        c = colors[0]
        r = ranks[0]
        return self._is_safe_pair(c, r, fw)

    def _hint_effect(self, view, action):
        fw = view.get('fireworks') or {}
        hand = view.get('partner_hand') or []
        kps = view.get('partner_card_knowledge') or []
        typ = action.get('action_type')
        if typ == 'REVEAL_COLOR':
            attr = action.get('color')
            is_color = True
        elif typ == 'REVEAL_RANK':
            attr = action.get('rank')
            is_color = False
        else:
            return 0, 0, 0
        new_safe = 0
        new_complete = 0
        gain = 0
        for j, ph in enumerate(hand):
            kp = kps[j] if j < len(kps) else None
            colors = self._kp_colors(kp, view)
            ranks = self._kp_ranks(kp)
            before = len(colors) * len(ranks)
            before_play = self._is_determined_playable(colors, ranks, fw)
            if is_color:
                match = (ph.get('color') == attr)
                if match:
                    colors = [attr]
                else:
                    colors = [c for c in colors if c != attr]
            else:
                match = (ph.get('rank') == attr)
                if match:
                    ranks = [attr]
                else:
                    ranks = [r for r in ranks if r != attr]
            after = len(colors) * len(ranks)
            if before > after:
                gain += before - after
            after_play = self._is_determined_playable(colors, ranks, fw)
            if after_play and not before_play:
                new_safe += 1
                c = colors[0]
                r = ranks[0]
                if fw.get(c, 0) == 4 and r == 4:
                    new_complete += 1
        return new_safe, new_complete, gain

    def _best_discard_by_useless(self, acts, view, own):
        best_act = None
        best_prob = -1.0
        for row, act in acts:
            if act.get('action_type') != 'DISCARD':
                continue
            idx = act.get('card_index')
            if idx is None or idx < 0 or idx >= len(own):
                continue
            _, _, _, useless_p = self._card_stats(own[idx], view)
            if useless_p > best_prob:
                best_prob = useless_p
                best_act = act
        return best_act, best_prob

    def _best_play_by_prob(self, acts, view, own):
        best_act = None
        best_prob = -1.0
        for row, act in acts:
            if act.get('action_type') != 'PLAY':
                continue
            idx = act.get('card_index')
            if idx is None or idx < 0 or idx >= len(own):
                continue
            _, _, safe_p, _ = self._card_stats(own[idx], view)
            if safe_p > best_prob:
                best_prob = safe_p
                best_act = act
        return best_act, best_prob

    def _select_fallback(self, c, remaining):
        if not remaining:
            return None
        res = None
        try:
            res = choose_fallback(self.fallback, c, remaining)
        except Exception:
            res = self.fallback(c, remaining)
        if isinstance(res, dict):
            if isinstance(res.get('action'), dict):
                return res['action']
            if 'action_type' in res:
                return res
        act = self._action_of(remaining[0])
        return act

    def fallback(self, c, rows):
        if not rows:
            return None
        return self._action_of(rows[0])

    def suggest(self, c, rows):
        if not rows:
            return None
        view = c.view
        fw = view.get('fireworks') or {}
        tokens = view.get('information_tokens', 0)
        lives = view.get('life_tokens', 3)
        own = view.get('own_card_knowledge') or []
        acts = self._rows_actions(rows)
        if not acts:
            return None

        # 1. 确定安全出牌
        safe_candidates = []
        for row, act in acts:
            if act.get('action_type') != 'PLAY':
                continue
            idx = act.get('card_index')
            if idx is None or idx < 0 or idx >= len(own):
                continue
            k = own[idx]
            pairs = self._candidate_pairs(k, view)
            if not pairs:
                continue
            if all(self._is_safe_pair(col, rk, fw) for col, rk in pairs):
                completion = any(fw.get(col, 0) == 4 and rk == 4 for col, rk in pairs)
                safe_candidates.append((0 if completion else 1, idx, act))
        if safe_candidates:
            safe_candidates.sort(key=lambda x: (x[0], x[1]))
            return safe_candidates[0][2]

        # 2. 确定无用弃牌
        if tokens < 8:
            for row, act in acts:
                if act.get('action_type') != 'DISCARD':
                    continue
                idx = act.get('card_index')
                if idx is None or idx < 0 or idx >= len(own):
                    continue
                _, useless_all, _, _ = self._card_stats(own[idx], view)
                if useless_all:
                    return act

        # 3. 能立即帮助伙伴确定可出牌的提示
        best_hint = None
        best_hint_key = (0, 0)
        if tokens >= 1:
            for row, act in acts:
                typ = act.get('action_type')
                if typ not in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    continue
                ns, nc, _ = self._hint_effect(view, act)
                key = (ns, nc)
                if ns > 0 and key > best_hint_key:
                    best_hint_key = key
                    best_hint = act
        if best_hint is not None:
            return best_hint

        # 4. 低风险弃牌（最可能无用的牌）
        if tokens < 8:
            disc, up = self._best_discard_by_useless(acts, view, own)
            if disc is not None and (tokens < 7 or up >= 0.4):
                return disc

        # 5. 信息增益提示
        if tokens >= 2:
            best_gain = 0
            gain_act = None
            for row, act in acts:
                typ = act.get('action_type')
                if typ not in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    continue
                _, _, g = self._hint_effect(view, act)
                if g > best_gain:
                    best_gain = g
                    gain_act = act
            if gain_act is not None and best_gain > 0:
                return gain_act

        # 6. 任何可弃牌
        if tokens < 8:
            disc, _ = self._best_discard_by_useless(acts, view, own)
            if disc is not None:
                return disc

        # 7. 成功率最高的出牌
        play, _ = self._best_play_by_prob(acts, view, own)
        if play is not None:
            return play

        # 8. 回退：保留可接受的非空子集，避免生命危急时的不确定出牌
        remaining = []
        for row, act in acts:
            if act.get('action_type') == 'PLAY' and lives <= 1:
                continue
            remaining.append(row)
        if not remaining:
            remaining = list(rows)
        return self._select_fallback(c, remaining)

    def selftest(self):
        class C:
            pass

        c = C()
        c.history = []
        c.space = {}

        # 安全出牌
        c.view = {
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 5,
            'life_tokens': 3,
            'own_card_knowledge': [
                {'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}
            ],
            'partner_hand': [{'color': 'R', 'rank': 0}],
            'partner_card_knowledge': [
                {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
            ],
            'deck_size': 10,
        }
        rows = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'DISCARD', 'card_index': 0}},
        ]
        a = self.suggest(c, rows)
        assert a == {'action_type': 'PLAY', 'card_index': 0}

        # 确定无用弃牌
        c.view['fireworks'] = {'R': 1, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
        a = self.suggest(c, rows)
        assert a == {'action_type': 'DISCARD', 'card_index': 0}

        # 提示立即帮助
        c.view = {
            'fireworks': {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0},
            'information_tokens': 5,
            'life_tokens': 3,
            'own_card_knowledge': [
                {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
            ],
            'partner_hand': [{'color': 'R', 'rank': 0}],
            'partner_card_knowledge': [
                {'color': None, 'rank': 0, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0]}
            ],
            'deck_size': 10,
        }
        rows = [
            {'action': {'action_type': 'PLAY', 'card_index': 0}},
            {'action': {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}},
        ]
        a = self.suggest(c, rows)
        assert a.get('action_type') == 'REVEAL_COLOR'

        # 无明确首选时的回退与空候选边界
        c.view['information_tokens'] = 0
        c.view['life_tokens'] = 1
        rows = [{'action': {'action_type': 'PLAY', 'card_index': 0}}]
        a = self.suggest(c, rows)
        assert a == {'action_type': 'PLAY', 'card_index': 0}
        assert self.suggest(c, []) is None
