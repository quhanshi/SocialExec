class Rules(Program):
    def _action_of(self, row):
        if isinstance(row, dict):
            if 'action' in row:
                return row['action']
            if 'action_type' in row:
                return row
        if hasattr(row, 'action'):
            return row.action
        return row

    def _actions(self, c, rows):
        acts = []
        if rows:
            for r in rows:
                a = self._action_of(r)
                if isinstance(a, dict):
                    acts.append(a)
        if not acts:
            space = getattr(c, 'space', None)
            if space:
                for a in space:
                    if isinstance(a, dict):
                        acts.append(a)
        if not acts:
            view = getattr(c, 'view', {})
            for a in view.get('legal_moves', []):
                if isinstance(a, dict):
                    acts.append(a)
        return acts

    def _cols(self, k):
        if not k:
            return []
        if k.get('color') is not None:
            return [k['color']]
        return list(k.get('plausible_colors', []))

    def _ranks(self, k):
        if not k:
            return []
        if k.get('rank') is not None:
            return [k['rank']]
        return list(k.get('plausible_ranks', []))

    def _combos(self, k):
        cols = self._cols(k)
        ranks = self._ranks(k)
        out = []
        for col in cols:
            for r in ranks:
                out.append((col, r))
        return out

    def _is_safe_play(self, k, fw):
        combos = self._combos(k)
        if not combos:
            return False
        for col, r in combos:
            if r != fw.get(col, 0):
                return False
        return True

    def _is_safe_knowledge(self, k, fw):
        return self._is_safe_play(k, fw)

    def _is_safe_discard(self, k, fw):
        combos = self._combos(k)
        if not combos:
            return False
        for col, r in combos:
            if not (r < fw.get(col, 0)):
                return False
        return True

    def _play_success_ratio(self, k, fw):
        combos = self._combos(k)
        if not combos:
            return 0.0
        good = 0
        for col, r in combos:
            if r == fw.get(col, 0):
                good += 1
        return good / float(len(combos))

    def _discard_useful_ratio(self, k, fw):
        combos = self._combos(k)
        if not combos:
            return 0.0
        useful = 0
        for col, r in combos:
            f = fw.get(col, 0)
            if f < 5 and r >= f:
                useful += 1
        return useful / float(len(combos))

    def _updated_knowledge(self, k, kind, prop, card):
        new = {
            'color': k.get('color') if k else None,
            'rank': k.get('rank') if k else None,
            'plausible_colors': list(k.get('plausible_colors', [])) if k else [],
            'plausible_ranks': list(k.get('plausible_ranks', [])) if k else []
        }
        if kind == 'color':
            if card.get('color') == prop:
                new['color'] = prop
                new['plausible_colors'] = [prop]
            else:
                new['plausible_colors'] = [x for x in new['plausible_colors'] if x != prop]
                if new['color'] == prop:
                    new['color'] = None
        else:
            if card.get('rank') == prop:
                new['rank'] = prop
                new['plausible_ranks'] = [prop]
            else:
                new['plausible_ranks'] = [x for x in new['plausible_ranks'] if x != prop]
                if new['rank'] == prop:
                    new['rank'] = None
        return new

    def _hint_score(self, act, view):
        typ = act.get('action_type')
        if typ == 'REVEAL_COLOR':
            kind = 'color'
            prop = act.get('color')
        elif typ == 'REVEAL_RANK':
            kind = 'rank'
            prop = act.get('rank')
        else:
            return 0
        hand = view.get('partner_hand', [])
        kn = view.get('partner_card_knowledge', [])
        fw = view.get('fireworks', {})
        if not hand or not kn:
            return 0
        helped = 0
        bonus = 0
        for i, card in enumerate(hand):
            if i >= len(kn):
                continue
            k = kn[i]
            ccol = card.get('color')
            crank = card.get('rank')
            f = fw.get(ccol, 0)
            if crank != f:
                continue
            if self._is_safe_knowledge(k, fw):
                continue
            nk = self._updated_knowledge(k, kind, prop, card)
            if self._is_safe_knowledge(nk, fw):
                helped += 1
                if f == 4:
                    bonus += 3
        if helped == 0:
            return 0
        return helped * 10 + bonus

    def fallback(self, c, rows):
        if not rows:
            return None
        return self._action_of(rows[0])

    def suggest(self, c, rows):
        view = getattr(c, 'view', {})
        acts = self._actions(c, rows)
        if not acts:
            return None
        fw = view.get('fireworks', {})
        own = view.get('own_card_knowledge', [])
        tokens = view.get('information_tokens', 0)

        for a in acts:
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    if self._is_safe_play(own[idx], fw):
                        return a

        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    if self._is_safe_discard(own[idx], fw):
                        return a

        best_hint = None
        best_score = 0
        any_hint = None
        for a in acts:
            typ = a.get('action_type')
            if typ in ('REVEAL_COLOR', 'REVEAL_RANK'):
                if any_hint is None:
                    any_hint = a
                sc = self._hint_score(a, view)
                if sc > best_score:
                    best_score = sc
                    best_hint = a
        if best_hint is not None:
            return best_hint

        if tokens >= 8 and any_hint is not None:
            return any_hint

        best_discard = None
        best_risk = None
        for a in acts:
            if a.get('action_type') == 'DISCARD':
                idx = a.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    risk = self._discard_useful_ratio(own[idx], fw)
                    if best_risk is None or risk < best_risk:
                        best_risk = risk
                        best_discard = a
        if best_discard is not None:
            return best_discard

        best_play = None
        best_success = -1.0
        for a in acts:
            if a.get('action_type') == 'PLAY':
                idx = a.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    succ = self._play_success_ratio(own[idx], fw)
                    if succ > best_success:
                        best_success = succ
                        best_play = a
        if best_play is not None:
            return best_play

        if any_hint is not None:
            return any_hint
        remaining = [{'action': a} for a in acts]
        return self.choose_fallback(self.fallback, c, remaining)

    def selftest(self):
        class Obj:
            pass
        def make_c(own, partner_hand, partner_know, fw, tokens, acts):
            c = Obj()
            c.view = {
                'fireworks': fw,
                'information_tokens': tokens,
                'life_tokens': 3,
                'own_card_knowledge': own,
                'partner_card_knowledge': partner_know,
                'partner_hand': partner_hand,
                'legal_moves': acts
            }
            c.space = acts
            c.history = []
            return c
        def rows_of(acts):
            return [{'action': a} for a in acts]
        unk = {'color': None, 'rank': None, 'plausible_colors': ['R','Y','G','W','B'], 'plausible_ranks': [0,1,2,3,4]}
        fw0 = {'R':0,'Y':0,'G':0,'W':0,'B':0}
        acts = [
            {'action_type':'PLAY','card_index':0},
            {'action_type':'DISCARD','card_index':0},
            {'action_type':'REVEAL_RANK','rank':0,'target_offset':1}
        ]
        own = [dict(unk) for _ in range(5)]
        own[0] = {'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]}
        c = make_c(own, [{'color':'R','rank':2}], [dict(unk)], fw0, 7, acts)
        a = self.suggest(c, rows_of(acts))
        assert a is not None and a.get('action_type') == 'PLAY' and a.get('card_index') == 0

        fw1 = {'R':1,'Y':0,'G':0,'W':0,'B':0}
        own2 = [dict(unk) for _ in range(5)]
        own2[0] = {'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]}
        c = make_c(own2, [{'color':'R','rank':2}], [dict(unk)], fw1, 7, acts)
        a = self.suggest(c, rows_of(acts))
        assert a is not None and a.get('action_type') == 'DISCARD' and a.get('card_index') == 0

        acts3 = [
            {'action_type':'PLAY','card_index':0},
            {'action_type':'REVEAL_COLOR','color':'R','target_offset':1},
            {'action_type':'REVEAL_RANK','rank':0,'target_offset':1}
        ]
        own3 = [dict(unk) for _ in range(5)]
        c = make_c(own3, [{'color':'R','rank':0}], [dict(unk)], fw0, 8, acts3)
        a = self.suggest(c, rows_of(acts3))
        assert a is not None and a.get('action_type') == 'REVEAL_RANK' and a.get('rank') == 0

        acts4 = [
            {'action_type':'REVEAL_COLOR','color':'R','target_offset':1},
            {'action_type':'REVEAL_RANK','rank':2,'target_offset':1}
        ]
        c = make_c(own3, [{'color':'R','rank':2}], [dict(unk)], fw0, 8, acts4)
        a = self.suggest(c, rows_of(acts4))
        assert a is not None and a.get('action_type') in ('REVEAL_COLOR','REVEAL_RANK')
        return True