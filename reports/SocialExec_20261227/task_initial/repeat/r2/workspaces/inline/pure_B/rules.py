class Rules(Program):
    def _safe_from_knowledge(self, k, fw):
        colors = k.get('plausible_colors') or []
        ranks = k.get('plausible_ranks') or []
        if not colors or not ranks:
            return False
        for col in colors:
            f = fw.get(col, 0)
            for r in ranks:
                if r != f:
                    return False
        return True

    def _hint_improves(self, view, act):
        hand = view.get('partner_hand') or []
        know = view.get('partner_card_knowledge') or []
        fw = view.get('fireworks') or {}
        new_know = []
        for j, card in enumerate(hand):
            k = know[j] if j < len(know) else {'color': None, 'rank': None, 'plausible_colors': [], 'plausible_ranks': []}
            col = k.get('color')
            rank = k.get('rank')
            pcols = list(k.get('plausible_colors') or [])
            pranks = list(k.get('plausible_ranks') or [])
            if act.get('action_type') == 'REVEAL_COLOR':
                ccol = act.get('color')
                if card.get('color') == ccol:
                    col = ccol
                    pcols = [ccol]
                else:
                    pcols = [x for x in pcols if x != ccol]
            else:
                rr = act.get('rank')
                if card.get('rank') == rr:
                    rank = rr
                    pranks = [rr]
                else:
                    pranks = [x for x in pranks if x != rr]
            if col is not None:
                pcols = [col]
            if rank is not None:
                pranks = [rank]
            new_know.append({'color': col, 'rank': rank, 'plausible_colors': pcols, 'plausible_ranks': pranks})
        for j in range(len(hand)):
            before = self._safe_from_knowledge(know[j] if j < len(know) else {}, fw)
            after = self._safe_from_knowledge(new_know[j], fw)
            if not before and after:
                return True
        return False

    def _discard_score(self, view, idx, k):
        fw = view.get('fireworks') or {}
        ncol = len(k.get('plausible_colors') or [])
        nrank = len(k.get('plausible_ranks') or [])
        score = ncol * nrank
        col = k.get('color')
        rank = k.get('rank')
        if col is not None:
            f = fw.get(col, 0)
            if f >= 5:
                score += 100
            if rank is not None and rank < f:
                score += 100
            if rank == 4 and f <= 3:
                score -= 50
        if rank == 0 and (col is None or fw.get(col, 0) == 0):
            score -= 30
        return score

    def fallback(self, c, rows):
        if not rows:
            return None
        for item in rows:
            act = item.get('action') if isinstance(item, dict) and 'action' in item else item
            if isinstance(act, dict):
                return act
        return None

    def suggest(self, c, rows):
        view = c.view
        if not rows:
            return None
        actions = []
        for item in rows:
            act = item.get('action') if isinstance(item, dict) and 'action' in item else item
            if isinstance(act, dict):
                actions.append(act)
        if not actions:
            return None
        own = view.get('own_card_knowledge') or []
        fw = view.get('fireworks') or {}
        safe_plays = []
        for act in actions:
            if act.get('action_type') == 'PLAY':
                idx = act.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    if self._safe_from_knowledge(own[idx], fw):
                        safe_plays.append(act)
        if safe_plays:
            safe_plays.sort(key=lambda a: a.get('card_index', 999))
            return safe_plays[0]
        token = view.get('information_tokens', 0)
        if token >= 2:
            good_hints = []
            for act in actions:
                if act.get('action_type') in ('REVEAL_COLOR', 'REVEAL_RANK'):
                    if self._hint_improves(view, act):
                        good_hints.append(act)
            if good_hints:
                good_hints.sort(key=lambda a: (a.get('action_type', ''), a.get('color', ''), a.get('rank', 0)))
                return good_hints[0]
        discards = []
        for act in actions:
            if act.get('action_type') == 'DISCARD':
                discards.append(act)
        if discards and token < 8:
            best = None
            best_score = None
            for act in discards:
                idx = act.get('card_index')
                if isinstance(idx, int) and 0 <= idx < len(own):
                    score = self._discard_score(view, idx, own[idx])
                    if best is None or score > best_score:
                        best = act
                        best_score = score
            if best is not None:
                return best
        return self.choose_fallback(self.fallback, c, rows)

    def selftest(self):
        class V:
            pass
        def mk(legal, own=None, partner=None, tokens=8, fw=None):
            v = V()
            base_own = own or [{'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]} for _ in range(5)]
            base_partner = partner or [{'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]} for _ in range(5)]
            hand = [{'color': 'R', 'rank': 0}, {'color': 'Y', 'rank': 1}, {'color': 'G', 'rank': 2}, {'color': 'W', 'rank': 3}, {'color': 'B', 'rank': 4}]
            v.deck_size = 40
            v.discard_pile = []
            v.fireworks = fw or {'R': 0, 'Y': 0, 'G': 0, 'W': 0, 'B': 0}
            v.information_tokens = tokens
            v.legal_moves = legal
            v.life_tokens = 3
            v.own_card_knowledge = base_own
            v.partner_card_knowledge = base_partner
            v.partner_hand = hand
            v.people = ['P0', 'P1']
            v.rank_copies = [3, 2, 2, 2, 1]
            v.round = 1
            v.seat = 'P0'
            c = V()
            c.view = v
            c.history = []
            c.space = legal
            return c
        play0 = {'action_type': 'PLAY', 'card_index': 0}
        rev = {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}
        own = [{'color': 'R', 'rank': 0, 'plausible_colors': ['R'], 'plausible_ranks': [0]}] + [{'color': None, 'rank': None, 'plausible_colors': ['R', 'Y', 'G', 'W', 'B'], 'plausible_ranks': [0, 1, 2, 3, 4]} for _ in range(4)]
        c = mk([play0, rev], own=own)
        rows = [{'action': a} for a in c.view.legal_moves]
        got = self.suggest(c, rows)
        assert got == play0, got
        rev2 = {'action_type': 'REVEAL_COLOR', 'color': 'R', 'target_offset': 1}
        c = mk([rev2], tokens=8)
        rows = [{'action': a} for a in c.view.legal_moves]
        got = self.suggest(c, rows)
        assert got in c.view.legal_moves, got
        disc = {'action_type': 'DISCARD', 'card_index': 0}
        rev3 = {'action_type': 'REVEAL_RANK', 'rank': 0, 'target_offset': 1}
        c = mk([disc, rev3], tokens=3, fw={'R': 1, 'Y': 2, 'G': 3, 'W': 4, 'B': 5})
        rows = [{'action': a} for a in c.view.legal_moves]
        got = self.suggest(c, rows)
        assert got.get('action_type') == 'DISCARD', got
        assert self.suggest(c, []) is None
        return True
