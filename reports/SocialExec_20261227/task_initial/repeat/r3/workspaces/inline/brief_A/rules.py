class Rules(Program):
    def _safe(self, k, fw):
        k = k or {}
        pc = [k['color']] if k.get('color') else list(k.get('plausible_colors') or [])
        pr = [k['rank']] if k.get('rank') is not None else list(k.get('plausible_ranks') or [])
        if not pc or not pr:
            return False
        for col in pc:
            if col not in fw:
                return False
            for r in pr:
                if r != fw[col]:
                    return False
        return True

    def _hint_new_safe(self, v, a):
        ph = v.get('partner_hand') or []
        pk = v.get('partner_card_knowledge') or []
        fw = v.get('fireworks') or {}
        typ = a.get('action_type')
        before = [self._safe(pk[i] if i < len(pk) else {}, fw) for i in range(len(ph))]
        cnt = 0
        for i, card in enumerate(ph):
            k = pk[i] if i < len(pk) else {}
            pc = [k['color']] if k.get('color') else list(k.get('plausible_colors') or [])
            pr = [k['rank']] if k.get('rank') is not None else list(k.get('plausible_ranks') or [])
            if typ == 'REVEAL_COLOR':
                val = a.get('color')
                if val is None:
                    continue
                if card.get('color') == val:
                    pc = [val]
                else:
                    pc = [c for c in pc if c != val]
            elif typ == 'REVEAL_RANK':
                val = a.get('rank')
                if val is None:
                    continue
                if card.get('rank') == val:
                    pr = [val]
                else:
                    pr = [r for r in pr if r != val]
            else:
                continue
            nk = {'plausible_colors': pc, 'plausible_ranks': pr}
            if not before[i] and self._safe(nk, fw):
                cnt += 1
        return cnt

    def suggest(self, c, rows):
        v = c.view
        if not rows:
            rows = [{'action': a} for a in v.get('legal_moves', [])]
        acts = [r.get('action') for r in rows if isinstance(r, dict) and r.get('action')]
        if not acts:
            return None
        fw = v.get('fireworks') or {}
        own = v.get('own_card_knowledge') or []
        for a in acts:
            if a.get('action_type') == 'PLAY':
                i = a.get('card_index')
                if isinstance(i, int) and 0 <= i < len(own) and self._safe(own[i], fw):
                    return a
        best = None
        best_score = 0
        if (v.get('information_tokens') or 0) > 0:
            for a in acts:
                if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    s = self._hint_new_safe(v, a)
                    if s > best_score:
                        best_score = s
                        best = a
        if best is not None and best_score > 0:
            return best
        rem = [r for r in rows if isinstance(r, dict) and (r.get('action') or {}).get('action_type') == 'DISCARD']
        if not rem:
            rem = [r for r in rows if isinstance(r, dict) and (r.get('action') or {}).get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK')]
        if not rem:
            rem = rows
        if not rem:
            return None
        return choose_fallback(self.fallback, c, rem)

    def fallback(self, c, rows):
        for r in rows:
            a = r.get('action') if isinstance(r, dict) else None
            if a and a.get('action_type') == 'DISCARD':
                return a
        for r in rows:
            a = r.get('action') if isinstance(r, dict) else None
            if a and a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                return a
        for r in rows:
            a = r.get('action') if isinstance(r, dict) else None
            if a:
                return a
        return None

    def selftest(self):
        class Dummy:
            def __init__(self, view):
                self.view = view
                self.history = []
                self.space = view.get('legal_moves', [])
        r = Rules()
        fw0 = {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
        unknown = {'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]}
        a0 = {'action_type': 'PLAY', 'card_index': 0}
        a1 = {'action_type': 'REVEAL_COLOR', 'color': 'Y', 'target_offset': 1}
        v1 = {'fireworks': fw0, 'information_tokens': 8, 'own_card_knowledge': [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}], 'partner_hand': [], 'partner_card_knowledge': [], 'legal_moves': [a0, a1]}
        assert r.suggest(Dummy(v1), [{'action': a0}, {'action': a1}]) == a0
        h0 = {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}
        h1 = {'action_type': 'REVEAL_COLOR', 'color': 'G', 'target_offset': 1}
        v2 = {'fireworks': fw0, 'information_tokens': 8, 'own_card_knowledge': [unknown], 'partner_hand': [{'color': 'G', 'rank': 0}], 'partner_card_knowledge': [unknown], 'legal_moves': [h0, h1]}
        assert r.suggest(Dummy(v2), [{'action': h0}, {'action': h1}]) == h0
        h2 = {'action_type': 'REVEAL_RANK', 'rank': 4, 'target_offset': 1}
        v3 = {'fireworks': fw0, 'information_tokens': 8, 'own_card_knowledge': [unknown], 'partner_hand': [{'color': 'G', 'rank': 4}], 'partner_card_knowledge': [unknown], 'legal_moves': [h1, h2]}
        got = r.suggest(Dummy(v3), [{'action': h1}, {'action': h2}])
        assert got in (h1, h2)
