class Rules(Program):
    def _safe(self, k, f):
        if not k:
            return False
        C = [k['color']] if k.get('color') else list(k.get('plausible_colors') or [])
        R = [k['rank']] if k.get('rank') is not None else list(k.get('plausible_ranks') or [])
        if not C or not R:
            return False
        return all(r == f.get(c, -1) for c in C for r in R)

    def _hint_value(self, view, a):
        hand = view.get('partner_hand', [])
        pknow = view.get('partner_card_knowledge', [])
        f = view.get('fireworks', {})
        kind = 'color' if a.get('action_type') == 'REVEAL_COLOR' else 'rank'
        val = a.get('color') if kind == 'color' else a.get('rank')
        total = 0.0
        for i, card in enumerate(hand):
            old = pknow[i] if i < len(pknow) else {'color': None, 'rank': None, 'plausible_colors': ['R','Y','G','W','B'], 'plausible_ranks': [0,1,2,3,4]}
            new = dict(old)
            new['plausible_colors'] = list(old.get('plausible_colors') or [])
            new['plausible_ranks'] = list(old.get('plausible_ranks') or [])
            if kind == 'color':
                match = card.get('color') == val
                if match:
                    new['color'] = val
                    new['plausible_colors'] = [val]
                else:
                    new['plausible_colors'] = [x for x in new['plausible_colors'] if x != val]
                    if new.get('color') == val:
                        new['color'] = None
                    if new.get('color') is None and len(new['plausible_colors']) == 1:
                        new['color'] = new['plausible_colors'][0]
            else:
                match = card.get('rank') == val
                if match:
                    new['rank'] = val
                    new['plausible_ranks'] = [val]
                else:
                    new['plausible_ranks'] = [x for x in new['plausible_ranks'] if x != val]
                    if new.get('rank') == val:
                        new['rank'] = None
                    if new.get('rank') is None and len(new['plausible_ranks']) == 1:
                        new['rank'] = new['plausible_ranks'][0]
            old_safe = self._safe(old, f)
            new_safe = self._safe(new, f)
            if new_safe and not old_safe:
                total += 10.0
            total += 0.1 * (len(old.get('plausible_colors') or []) + len(old.get('plausible_ranks') or []) - len(new['plausible_colors']) - len(new['plausible_ranks']))
            if match:
                total += 0.2
        return total

    def _discard_risk(self, view, idx):
        own = view.get('own_card_knowledge', [])
        if not (0 <= idx < len(own)):
            return 0.5
        k = own[idx]
        f = view.get('fireworks', {})
        C = [k['color']] if k.get('color') else list(k.get('plausible_colors') or [])
        R = [k['rank']] if k.get('rank') is not None else list(k.get('plausible_ranks') or [])
        if not C or not R:
            return 0.5
        useful = 0
        total = 0
        for c in C:
            for r in R:
                total += 1
                if f.get(c, 5) < 5 and r >= f.get(c, 0):
                    useful += 1
        return useful / total if total else 0.5

    def fallback(self, c, rows):
        return rows[0]['action'] if rows else None

    def suggest(self, c, rows):
        view = c.view
        f = view.get('fireworks', {})
        if not rows:
            rows = [{'action': a} for a in view.get('legal_moves', [])]
        if not rows:
            return None
        for row in rows:
            a = row['action']
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                own = view.get('own_card_knowledge', [])
                if 0 <= idx < len(own) and self._safe(own[idx], f):
                    return a
        best_hint = None
        best_val = 5.0
        for row in rows:
            a = row['action']
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                v = self._hint_value(view, a)
                if v > best_val:
                    best_val = v
                    best_hint = a
        if best_hint is not None:
            return best_hint
        def score(row):
            a = row['action']
            t = a.get('action_type')
            if t == 'DISCARD':
                return self._discard_risk(view, a.get('card_index'))
            if t in ('REVEAL_COLOR', 'REVEAL_RANK'):
                return 2.0 - 0.01 * self._hint_value(view, a)
            if t == 'PLAY':
                return 50.0
            return 10.0
        remaining = sorted(rows, key=score)
        return choose_fallback(self.fallback, c, remaining)

    def selftest(self):
        class C:
            pass
        def run(view, acts):
            c = C()
            c.view = view
            c.history = []
            view['legal_moves'] = acts
            c.space = {'legal_moves': acts}
            rows = [{'action': a} for a in acts]
            return self.suggest(c, rows)
        base = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
        acts1 = [{'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'DISCARD', 'card_index': 1}]
        v1 = {'fireworks': dict(base), 'own_card_knowledge': [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}, {}], 'partner_hand': [], 'partner_card_knowledge': []}
        assert run(v1, acts1) == acts1[0]
        acts2 = [{'action_type': 'DISCARD', 'card_index': 0}, {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}]
        v2 = {'fireworks': dict(base), 'own_card_knowledge': [{}], 'partner_hand': [{'color': 'R', 'rank': 0}], 'partner_card_knowledge': [{'color': None, 'rank': 0, 'plausible_colors': ['R','Y','G','W','B'], 'plausible_ranks': [0]}]}
        assert run(v2, acts2) == acts2[1]
        acts3 = [{'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}]
        v3 = {'fireworks': dict(base), 'information_tokens': 8, 'own_card_knowledge': [{}], 'partner_hand': [{'color': 'R', 'rank': 0}], 'partner_card_knowledge': [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}]}
        assert run(v3, acts3) == acts3[0]
        acts4 = [{'action_type': 'PLAY', 'card_index': 0}, {'action_type': 'DISCARD', 'card_index': 0}]
        v4 = {'fireworks': dict(base), 'own_card_knowledge': [{}], 'partner_hand': [], 'partner_card_knowledge': []}
        got = run(v4, acts4)
        assert got in acts4 and got.get('action_type') == 'DISCARD'
