class Rules(Program):
    def fallback(self, c, rows):
        if not rows:
            return None
        r = rows[0]
        return r.get('action', r)

    def suggest(self, c, rows):
        if not rows:
            return None
        view = c.view
        fire = view.get('fireworks', {})
        own = view.get('own_card_knowledge', [])
        partner_hand = view.get('partner_hand', [])
        partner_know = view.get('partner_card_knowledge', [])
        tokens = view.get('information_tokens', 0)
        acts = [r.get('action', r) for r in rows]

        best_safe = None
        best_safe_score = -1
        for a in acts:
            if a.get('action_type') != 'PLAY':
                continue
            idx = a.get('card_index')
            if idx is None or idx >= len(own):
                continue
            k = own[idx]
            cols = k.get('plausible_colors') or []
            ranks = k.get('plausible_ranks') or []
            if k.get('color') is not None:
                cols = [k['color']]
            if k.get('rank') is not None:
                ranks = [k['rank']]
            if not cols or not ranks:
                continue
            ok = True
            for col in cols:
                for rk in ranks:
                    if fire.get(col) != rk:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                col = cols[0]
                rk = ranks[0]
                score = 100 + (20 if fire.get(col, 0) == 4 and rk == 4 else 0) + fire.get(col, 0)
                if score > best_safe_score:
                    best_safe_score = score
                    best_safe = a
        if best_safe is not None:
            return best_safe

        best_hint = None
        best_hint_score = -1
        for a in acts:
            at = a.get('action_type')
            if at not in ('REVEAL_COLOR', 'REVEAL_RANK') or tokens <= 0:
                continue
            gain = 0
            safe_after = False
            if at == 'REVEAL_COLOR':
                col = a.get('color')
                for i, card in enumerate(partner_hand):
                    if card.get('color') != col:
                        continue
                    gain += 1
                    pk = partner_know[i] if i < len(partner_know) else {}
                    ranks = pk.get('plausible_ranks') or []
                    if pk.get('rank') is not None:
                        ranks = [pk['rank']]
                    if ranks and all(r == fire.get(col) for r in ranks):
                        safe_after = True
            else:
                rk = a.get('rank')
                for i, card in enumerate(partner_hand):
                    if card.get('rank') != rk:
                        continue
                    gain += 1
                    pk = partner_know[i] if i < len(partner_know) else {}
                    cols = pk.get('plausible_colors') or []
                    if pk.get('color') is not None:
                        cols = [pk['color']]
                    if cols and all(fire.get(col) == rk for col in cols):
                        safe_after = True
            if gain > 0:
                score = (50 if safe_after else 10) + gain
                if score > best_hint_score:
                    best_hint_score = score
                    best_hint = a
        if best_hint is not None and best_hint_score >= 50:
            return best_hint

        best_discard = None
        best_risk = None
        for a in acts:
            if a.get('action_type') != 'DISCARD':
                continue
            idx = a.get('card_index')
            k = own[idx] if idx is not None and idx < len(own) else {}
            cols = k.get('plausible_colors') or []
            ranks = k.get('plausible_ranks') or []
            if k.get('color') is not None:
                cols = [k['color']]
            if k.get('rank') is not None:
                ranks = [k['rank']]
            risk = 5.0
            if k.get('color') is not None and k.get('rank') is not None:
                col = k['color']
                rk = k['rank']
                cur = fire.get(col, 0)
                if rk < cur:
                    risk = 0
                elif rk == cur:
                    risk = 100
                else:
                    risk = 10 + (rk - cur)
            else:
                all_old = bool(cols and ranks)
                if all_old:
                    for col in cols:
                        for rk in ranks:
                            if rk >= fire.get(col, 0):
                                all_old = False
                                break
                        if not all_old:
                            break
                if all_old:
                    risk = 1
                else:
                    critical = False
                    for col in cols:
                        if fire.get(col, 0) in ranks:
                            critical = True
                            break
                    risk = 50 if critical else 15
            if best_risk is None or risk < best_risk:
                best_risk = risk
                best_discard = a
        if best_discard is not None:
            return best_discard

        if best_hint is not None:
            return best_hint

        return choose_fallback(self.fallback, c, rows)
