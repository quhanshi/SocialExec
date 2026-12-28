class Rules(Program):
    def _known(self, k):
        col = k.get('color')
        if col is None:
            pc = k.get('plausible_colors') or []
            if len(pc) == 1:
                col = pc[0]
        rank = k.get('rank')
        if rank is None:
            pr = k.get('plausible_ranks') or []
            if len(pr) == 1:
                rank = pr[0]
        return col, rank

    def _safe(self, i, view):
        ok = view.get('own_card_knowledge') or []
        if i >= len(ok):
            return False
        col, rank = self._known(ok[i])
        if col is None or rank is None:
            return False
        return view.get('fireworks', {}).get(col, 0) == rank

    def _hint_helps(self, action, view):
        fw = view.get('fireworks', {})
        ph = view.get('partner_hand') or []
        pk = view.get('partner_card_knowledge') or []
        at = action.get('action_type')
        for j, card in enumerate(ph):
            if at == 'REVEAL_COLOR':
                if card.get('color') != action.get('color'):
                    continue
            elif at == 'REVEAL_RANK':
                if card.get('rank') != action.get('rank'):
                    continue
            else:
                continue
            k = pk[j] if j < len(pk) else {}
            oc, orank = self._known(k)
            before = (oc is not None and orank is not None and fw.get(oc, 0) == orank)
            if at == 'REVEAL_COLOR':
                nc = action.get('color')
                nr = orank
            else:
                nc = oc
                nr = action.get('rank')
            after = (nc is not None and nr is not None and fw.get(nc, 0) == nr)
            if after and not before:
                return True
        return False

    def _useless_discard(self, i, view):
        ok = view.get('own_card_knowledge') or []
        if i >= len(ok):
            return False
        col, rank = self._known(ok[i])
        if col is None or rank is None:
            return False
        fw = view.get('fireworks', {})
        return fw.get(col, 0) > rank or fw.get(col, 0) >= 5

    def suggest(self, c, rows):
        if not rows:
            return None
        actions = []
        for r in rows:
            if isinstance(r, dict) and 'action' in r:
                actions.append(r['action'])
            else:
                actions.append(r)
        view = c.view
        life = view.get('life_tokens', 3)
        tokens = view.get('information_tokens', 0)
        for a in actions:
            if a.get('action_type') == 'PLAY':
                i = a.get('card_index')
                if i is not None and self._safe(i, view):
                    return a
        if tokens > 0:
            for a in actions:
                if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK') and self._hint_helps(a, view):
                    return a
        discards = [a for a in actions if a.get('action_type') == 'DISCARD']
        for a in discards:
            i = a.get('card_index')
            if i is not None and self._useless_discard(i, view):
                return a
        if life <= 1:
            if discards:
                return discards[0]
            for a in actions:
                if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    return a
        if discards:
            return discards[0]
        for a in actions:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                return a
        plays = [a for a in actions if a.get('action_type') == 'PLAY']
        if plays:
            best = None
            best_score = -1
            ok = view.get('own_card_knowledge') or []
            for a in plays:
                i = a.get('card_index')
                score = 0
                if i is not None and i < len(ok):
                    col, rank = self._known(ok[i])
                    if col is not None:
                        score += 1
                    if rank is not None:
                        score += 1
                if score > best_score:
                    best_score = score
                    best = a
            return best
        return choose_fallback(self.fallback, c, rows)

    def fallback(self, c, rows):
        if not rows:
            return None
        r = rows[0]
        if isinstance(r, dict) and 'action' in r:
            return r['action']
        return r
