class Rules(Program):
    def _get(self, obj, key, default=None):
        if obj is None:
            return default
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    def _rows_actions(self, rows):
        out = []
        if not rows:
            return out
        for r in rows:
            a = None
            if isinstance(r, dict):
                if 'action' in r:
                    a = r['action']
                elif 'action_type' in r:
                    a = r
            else:
                a = getattr(r, 'action', None)
                if a is None:
                    a = r
            if a is not None:
                out.append(a)
        return out

    def _plausible_colors(self, k):
        allc = ['R', 'Y', 'G', 'W', 'B']
        if k is None:
            return allc
        pc = self._get(k, 'plausible_colors', None)
        if pc:
            return list(pc)
        c = self._get(k, 'color', None)
        if c:
            return [c]
        return allc

    def _plausible_ranks(self, k):
        allr = [0, 1, 2, 3, 4]
        if k is None:
            return allr
        pr = self._get(k, 'plausible_ranks', None)
        if pr:
            return list(pr)
        r = self._get(k, 'rank', None)
        if r is not None:
            return [r]
        return allr

    def _safe_from_knowledge(self, k, fireworks):
        colors = self._plausible_colors(k)
        ranks = self._plausible_ranks(k)
        if not colors or not ranks:
            return False
        for c in colors:
            for r in ranks:
                if fireworks.get(c, 0) != r:
                    return False
        return True

    def _safe_slot(self, view, idx):
        if idx is None:
            return False
        own = view.get('own_card_knowledge') or []
        try:
            idx = int(idx)
        except Exception:
            return False
        if idx < 0 or idx >= len(own):
            return False
        return self._safe_from_knowledge(own[idx], view.get('fireworks') or {})

    def _play_prob(self, k, fireworks):
        colors = self._plausible_colors(k)
        ranks = self._plausible_ranks(k)
        total = len(colors) * len(ranks)
        if total <= 0:
            return 0.0
        good = 0
        for c in colors:
            for r in ranks:
                if fireworks.get(c, 0) == r:
                    good += 1
        return float(good) / float(total)

    def _best_risky_play(self, actions, view):
        fireworks = view.get('fireworks') or {}
        own = view.get('own_card_knowledge') or []
        best = None
        best_p = 0.0
        for a in actions:
            if self._get(a, 'action_type') != 'PLAY':
                continue
            idx = self._get(a, 'card_index')
            try:
                idx = int(idx)
            except Exception:
                continue
            if idx < 0 or idx >= len(own):
                continue
            p = self._play_prob(own[idx], fireworks)
            if p > best_p:
                best_p = p
                best = a
        return best if best_p > 0.0 else None

    def _hint_help_count(self, action, view):
        typ = self._get(action, 'action_type')
        if typ not in ('REVEAL_COLOR', 'REVEAL_RANK'):
            return 0
        hand = view.get('partner_hand') or []
        knowledge = view.get('partner_card_knowledge') or []
        fireworks = view.get('fireworks') or {}
        if not hand or not knowledge:
            return 0
        n = min(len(hand), len(knowledge))
        newk = []
        for i in range(n):
            k = knowledge[i]
            newk.append({
                'plausible_colors': self._plausible_colors(k),
                'plausible_ranks': self._plausible_ranks(k),
            })
        for i in range(n):
            card = hand[i]
            actual_color = self._get(card, 'color')
            actual_rank = self._get(card, 'rank')
            if typ == 'REVEAL_COLOR':
                hc = self._get(action, 'color')
                if actual_color == hc:
                    newk[i]['plausible_colors'] = [hc]
                else:
                    newk[i]['plausible_colors'] = [c for c in newk[i]['plausible_colors'] if c != hc]
            else:
                hr = self._get(action, 'rank')
                if actual_rank == hr:
                    newk[i]['plausible_ranks'] = [hr]
                else:
                    newk[i]['plausible_ranks'] = [r for r in newk[i]['plausible_ranks'] if r != hr]
        count = 0
        for i in range(n):
            before = self._safe_from_knowledge(knowledge[i], fireworks)
            after = self._safe_from_knowledge(newk[i], fireworks)
            if after and not before:
                card = hand[i]
                actual_color = self._get(card, 'color')
                actual_rank = self._get(card, 'rank')
                if fireworks.get(actual_color, 0) == actual_rank:
                    count += 1
        return count

    def _best_helpful_hint(self, actions, view):
        best = None
        best_n = 0
        for a in actions:
            typ = self._get(a, 'action_type')
            if typ not in ('REVEAL_COLOR', 'REVEAL_RANK'):
                continue
            n = self._hint_help_count(a, view)
            if n > best_n:
                best_n = n
                best = a
        return best if best_n > 0 else None

    def _discard_score(self, k, fireworks):
        colors = self._plausible_colors(k)
        ranks = self._plausible_ranks(k)
        if not colors or not ranks:
            return 0.0
        combos = [(c, r) for c in colors for r in ranks]
        if not combos:
            return 0.0
        all_dead = True
        for c, r in combos:
            if fireworks.get(c, 0) <= r:
                all_dead = False
                break
        if all_dead:
            return 1000.0
        if len(colors) == 1 and fireworks.get(colors[0], 0) >= 5:
            return 900.0
        can_play = False
        for c, r in combos:
            if fireworks.get(c, 0) == r:
                can_play = True
                break
        score = float(len(colors) * len(ranks))
        if can_play:
            score -= 100.0
        return score

    def _best_discard(self, actions, view):
        fireworks = view.get('fireworks') or {}
        own = view.get('own_card_knowledge') or []
        best = None
        best_s = None
        for a in actions:
            if self._get(a, 'action_type') != 'DISCARD':
                continue
            idx = self._get(a, 'card_index')
            try:
                idx = int(idx)
            except Exception:
                continue
            if idx < 0 or idx >= len(own):
                s = 0.0
            else:
                s = self._discard_score(own[idx], fireworks)
            if best_s is None or s > best_s:
                best_s = s
                best = a
        return best

    def _choose(self, c, remaining):
        fn = getattr(self, 'choose_fallback', None)
        if fn is not None:
            return fn(self.fallback, c, remaining)
        try:
            return choose_fallback(self.fallback, c, remaining)
        except NameError:
            return self.fallback(c, remaining)

    def fallback(self, c, rows):
        actions = self._rows_actions(rows)
        return actions[0] if actions else None

    def suggest(self, c, rows):
        actions = self._rows_actions(rows)
        if not actions:
            return None
        view = self._get(c, 'view', {})
        if view is None:
            view = {}
        tokens = self._get(view, 'information_tokens', 0)
        for a in actions:
            if self._get(a, 'action_type') == 'PLAY':
                if self._safe_slot(view, self._get(a, 'card_index')):
                    return a
        if self._get(view, 'deck_size', 0) == 0 and self._get(view, 'life_tokens', 0) >= 2:
            a = self._best_risky_play(actions, view)
            if a is not None:
                return a
        if tokens and tokens > 0:
            a = self._best_helpful_hint(actions, view)
            if a is not None:
                return a
        if tokens is not None and tokens < 8:
            discards = [a for a in actions if self._get(a, 'action_type') == 'DISCARD']
            if discards:
                a = self._best_discard(discards, view)
                if a is not None:
                    return a
        if tokens and tokens > 0:
            for a in actions:
                if self._get(a, 'action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    return a
        if self._get(view, 'life_tokens', 0) >= 1:
            a = self._best_risky_play(actions, view)
            if a is not None:
                return a
        return self._choose(c, rows)
