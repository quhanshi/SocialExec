class Rules(Program):
    def _safe(self, v, idx):
        ks = v.get('own_card_knowledge') or []
        if idx is None or idx < 0 or idx >= len(ks):
            return False
        k = ks[idx]
        cs = k.get('plausible_colors') or []
        rs = k.get('plausible_ranks') or []
        if not cs or len(rs) != 1:
            return False
        r = rs[0]
        fw = v.get('fireworks') or {}
        return all(fw.get(c, 0) == r for c in cs)

    def _useless(self, v, idx):
        ks = v.get('own_card_knowledge') or []
        if idx is None or idx < 0 or idx >= len(ks):
            return False
        k = ks[idx]
        cs = k.get('plausible_colors') or []
        rs = k.get('plausible_ranks') or []
        if not cs:
            return False
        fw = v.get('fireworks') or {}
        if all(fw.get(c, 0) >= 5 for c in cs):
            return True
        if len(rs) == 1:
            r = rs[0]
            if all(fw.get(c, 0) > r for c in cs):
                return True
        return False

    def _hint_score(self, v, a):
        hand = v.get('partner_hand') or []
        ks = v.get('partner_card_knowledge') or []
        fw = v.get('fireworks') or {}
        t = a.get('action_type')
        if t not in ('REVEAL_COLOR', 'REVEAL_RANK'):
            return 0
        val = a.get('color') if t == 'REVEAL_COLOR' else a.get('rank')
        score = 0
        for i, card in enumerate(hand):
            if i >= len(ks) or not isinstance(card, dict):
                break
            k = ks[i] if isinstance(ks[i], dict) else {}
            cs = list(k.get('plausible_colors') or [])
            rs = list(k.get('plausible_ranks') or [])
            c = card.get('color')
            r = card.get('rank')
            if t == 'REVEAL_COLOR':
                match = (c == val)
                unknown = len(cs) > 1 or k.get('color') is None
                other = len(rs) == 1 or k.get('rank') is not None
            else:
                match = (r == val)
                unknown = len(rs) > 1 or k.get('rank') is None
                other = len(cs) == 1 or k.get('color') is not None
            if match and unknown and r == fw.get(c, 0):
                score += 1
                if other:
                    score += 1
            if not cs or not rs:
                continue
            before_safe = True
            for cc in cs:
                for rr in rs:
                    if rr != fw.get(cc, 0):
                        before_safe = False
                        break
                if not before_safe:
                    break
            if t == 'REVEAL_COLOR':
                if c == val:
                    new_cs = [val]
                else:
                    new_cs = [cc for cc in cs if cc != val]
                new_rs = rs
            else:
                if r == val:
                    new_rs = [val]
                else:
                    new_rs = [rr for rr in rs if rr != val]
                new_cs = cs
            after_safe = bool(new_cs) and bool(new_rs)
            if after_safe:
                for cc in new_cs:
                    for rr in new_rs:
                        if rr != fw.get(cc, 0):
                            after_safe = False
                            break
                    if not after_safe:
                        break
            if not before_safe and after_safe:
                score += 4
        return score

    def _play_prob(self, v, idx):
        ks = v.get('own_card_knowledge') or []
        if idx is None or idx < 0 or idx >= len(ks):
            return 0.0
        k = ks[idx]
        cs = k.get('plausible_colors') or []
        rs = k.get('plausible_ranks') or []
        if not cs or not rs:
            return 0.0
        fw = v.get('fireworks') or {}
        good = 0
        for c in cs:
            for r in rs:
                if r == fw.get(c, 0):
                    good += 1
        return good / float(len(cs) * len(rs))

    def fallback(self, c, rows):
        if not rows:
            return None
        row = rows[0]
        if isinstance(row, dict):
            return row.get('action')
        return None

    def suggest(self, c, rows):
        if not rows:
            return None
        v = c.view
        acts = []
        for row in rows:
            if isinstance(row, dict) and row.get('action'):
                acts.append((row, row['action']))
        if not acts:
            return None
        for row, a in acts:
            if a.get('action_type') == 'PLAY' and self._safe(v, a.get('card_index')):
                return a
        for row, a in acts:
            if a.get('action_type') == 'DISCARD' and self._useless(v, a.get('card_index')):
                return a
        best = None
        best_score = 0
        for row, a in acts:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                s = self._hint_score(v, a)
                if s > best_score:
                    best_score = s
                    best = a
        if best is not None:
            return best
        if v.get('information_tokens', 0) >= 8:
            for row, a in acts:
                if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    return a
        for row, a in acts:
            if a.get('action_type') == 'DISCARD':
                return a
        if v.get('life_tokens', 0) > 1:
            best_p = -1.0
            best_a = None
            for row, a in acts:
                if a.get('action_type') == 'PLAY':
                    p = self._play_prob(v, a.get('card_index'))
                    if p > best_p:
                        best_p = p
                        best_a = a
            if best_a is not None and best_p > 0:
                return best_a
        for row, a in acts:
            if a.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                return a
        remaining = [row for row, a in acts]
        return choose_fallback(self.fallback, c, remaining)

    def check_candidate(self, view, move):
        if not isinstance(view, dict) or not isinstance(move, dict):
            return None
        t = move.get('action_type')
        fw = view.get('fireworks') or {}
        if t == 'PLAY':
            idx = move.get('card_index')
            ks = view.get('own_card_knowledge') or []
            if not isinstance(idx, int) or idx < 0 or idx >= len(ks):
                return "PLAY index is not a current own hand slot"
            k = ks[idx] or {}
            cs = k.get('plausible_colors') or []
            rs = k.get('plausible_ranks') or []
            if not cs or not rs:
                return None
            if self._play_prob(view, idx) == 0.0:
                return "PLAY slot %s cannot advance: no plausible color/rank equals its firework count" % idx
            return None
        if t == 'DISCARD':
            if view.get('information_tokens', 0) >= 8:
                return "DISCARD cannot earn a token: information tokens are already at maximum 8"
            return None
        if t in ('REVEAL_COLOR', 'REVEAL_RANK'):
            if view.get('information_tokens', 0) <= 0:
                return "Hint cannot be paid: no information tokens remain"
            hand = view.get('partner_hand') or []
            if t == 'REVEAL_COLOR':
                col = move.get('color')
                if not any(isinstance(card, dict) and card.get('color') == col for card in hand):
                    return "REVEAL_COLOR %s matches no partner card" % col
            else:
                rank = move.get('rank')
                if not any(isinstance(card, dict) and card.get('rank') == rank for card in hand):
                    return "REVEAL_RANK %s matches no partner card" % rank
            return None
        return None

    def forecast(self, c, move):
        if not isinstance(c, dict) and not hasattr(c, 'view'):
            return None
        view = c.view if hasattr(c, 'view') else c
        if not isinstance(view, dict):
            return None
        if view.get('life_tokens', 0) <= 0:
            return None
        fw = view.get('fireworks') or {}
        if all(fw.get(col, 0) >= 5 for col in fw):
            return None
        fw2 = dict(fw)
        partner_knowledge = view.get('partner_card_knowledge') or []
        pk2 = []
        for k in partner_knowledge:
            if isinstance(k, dict):
                pk2.append({
                    'color': k.get('color'),
                    'rank': k.get('rank'),
                    'plausible_colors': list(k.get('plausible_colors') or []),
                    'plausible_ranks': list(k.get('plausible_ranks') or [])
                })
            else:
                pk2.append(k)
        partner_hand = view.get('partner_hand') or []
        info_tokens = view.get('information_tokens', 0)
        life_tokens = view.get('life_tokens', 3)
        if isinstance(move, dict):
            t = move.get('action_type')
            if t == 'REVEAL_COLOR':
                col = move.get('color')
                if col is not None:
                    for i, card in enumerate(partner_hand):
                        if i >= len(pk2):
                            break
                        k = pk2[i]
                        if not isinstance(k, dict):
                            continue
                        actual_col = card.get('color') if isinstance(card, dict) else None
                        if actual_col == col:
                            k['plausible_colors'] = [col]
                        else:
                            if col in k.get('plausible_colors', []):
                                k['plausible_colors'] = [c for c in k['plausible_colors'] if c != col]
            elif t == 'REVEAL_RANK':
                rank = move.get('rank')
                if rank is not None:
                    for i, card in enumerate(partner_hand):
                        if i >= len(pk2):
                            break
                        k = pk2[i]
                        if not isinstance(k, dict):
                            continue
                        actual_rank = card.get('rank') if isinstance(card, dict) else None
                        if actual_rank == rank:
                            k['plausible_ranks'] = [rank]
                        else:
                            if rank in k.get('plausible_ranks', []):
                                k['plausible_ranks'] = [r for r in k['plausible_ranks'] if r != rank]
            elif t == 'PLAY':
                idx = move.get('card_index')
                if isinstance(idx, int):
                    p_succ = self._play_prob(view, idx)
                    if p_succ > 0.5:
                        own_k = view.get('own_card_knowledge') or []
                        if idx < len(own_k) and isinstance(own_k[idx], dict):
                            k = own_k[idx]
                            cs = k.get('plausible_colors') or []
                            rs = k.get('plausible_ranks') or []
                            if len(cs) == 1 and len(rs) == 1:
                                col = cs[0]
                                r = rs[0]
                                if fw2.get(col, 0) == r:
                                    fw2[col] = fw2.get(col, 0) + 1
            elif t == 'DISCARD':
                info_tokens = min(8, info_tokens + 1)
        n_safe = 0
        p_max = 0.0
        for i, card in enumerate(partner_hand):
            if i >= len(pk2):
                break
            k = pk2[i]
            if not isinstance(k, dict):
                continue
            cs = k.get('plausible_colors') or []
            rs = k.get('plausible_ranks') or []
            if not cs or not rs:
                continue
            all_safe = True
            for col in cs:
                for r in rs:
                    if r != fw2.get(col, 0):
                        all_safe = False
                        break
                if not all_safe:
                    break
            if all_safe:
                n_safe += 1
            good = 0
            total = len(cs) * len(rs)
            for col in cs:
                for r in rs:
                    if r == fw2.get(col, 0):
                        good += 1
            if total > 0:
                p = good / float(total)
                if p > p_max:
                    p_max = p
        if n_safe > 0:
            prob = 0.9
        elif p_max > 0.8:
            prob = 0.6
        elif p_max > 0.5:
            prob = 0.4
        elif p_max > 0.2:
            prob = 0.2
        else:
            prob = 0.05
        if n_safe == 0 and life_tokens <= 1:
            prob *= 0.5
        if n_safe == 0 and info_tokens >= 8:
            prob *= 0.8
        if prob < 0.0:
            prob = 0.0
        if prob > 1.0:
            prob = 1.0
        return prob
