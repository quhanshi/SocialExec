class Rules(Program):
    COLORS = ("R", "Y", "G", "W", "B")

    def _action(self, row):
        if isinstance(row, dict) and "action" in row:
            return row["action"]
        return row

    def _actions(self, rows):
        return [self._action(r) for r in (rows or [])]

    def _view(self, c):
        return c.view

    def _known_color(self, k):
        if not k:
            return None
        col = k.get("color")
        if col:
            return col
        pcs = k.get("plausible_colors") or []
        if len(pcs) == 1:
            return pcs[0]
        return None

    def _known_rank(self, k):
        if not k:
            return None
        rank = k.get("rank")
        if rank is not None:
            return rank
        prs = k.get("plausible_ranks") or []
        if len(prs) == 1:
            return prs[0]
        return None

    def _plausible_colors(self, k):
        if not k:
            return list(self.COLORS)
        pcs = k.get("plausible_colors") or []
        if pcs:
            return list(pcs)
        col = k.get("color")
        if col:
            return [col]
        return list(self.COLORS)

    def _plausible_ranks(self, k):
        if not k:
            return [0, 1, 2, 3, 4]
        prs = k.get("plausible_ranks") or []
        if prs:
            return list(prs)
        rank = k.get("rank")
        if rank is not None:
            return [rank]
        return [0, 1, 2, 3, 4]

    def _fireworks(self, view):
        return view.get("fireworks") or {}

    def _is_safe_play(self, c, a):
        if a.get("action_type") != "PLAY":
            return False
        idx = a.get("card_index")
        own = self._view(c).get("own_card_knowledge") or []
        if idx is None or idx < 0 or idx >= len(own):
            return False
        k = own[idx]
        col = self._known_color(k)
        rank = self._known_rank(k)
        if col is None or rank is None:
            return False
        fw = self._fireworks(self._view(c)).get(col, 0)
        return fw < 5 and rank == fw

    def _is_safe_discard(self, c, a):
        if a.get("action_type") != "DISCARD":
            return False
        idx = a.get("card_index")
        own = self._view(c).get("own_card_knowledge") or []
        if idx is None or idx < 0 or idx >= len(own):
            return False
        k = own[idx]
        col = self._known_color(k)
        rank = self._known_rank(k)
        fw = self._fireworks(self._view(c))
        pcs = self._plausible_colors(k)
        if col is not None:
            f = fw.get(col, 0)
            if f >= 5:
                return True
            if rank is not None and rank < f:
                return True
        if pcs and all(fw.get(p, 0) >= 5 for p in pcs):
            return True
        if rank is not None:
            if all(fw.get(p, 0) >= 5 or rank < fw.get(p, 0) for p in pcs):
                return True
        return False

    def _play_prob(self, c, a):
        if a.get("action_type") != "PLAY":
            return 0.0
        idx = a.get("card_index")
        own = self._view(c).get("own_card_knowledge") or []
        if idx is None or idx < 0 or idx >= len(own):
            return 0.0
        k = own[idx]
        pcs = self._plausible_colors(k)
        prs = self._plausible_ranks(k)
        total = len(pcs) * len(prs)
        if total <= 0:
            return 0.0
        fw = self._fireworks(self._view(c))
        good = 0
        for col in pcs:
            f = fw.get(col, 0)
            if f < 5:
                for r in prs:
                    if r == f:
                        good += 1
        return float(good) / float(total)

    def _discard_risk(self, c, a):
        return self._play_prob(c, a)

    def _knowledge_can_be_playable(self, k, fw):
        pcs = self._plausible_colors(k)
        prs = self._plausible_ranks(k)
        for col in pcs:
            f = fw.get(col, 0)
            if f < 5 and f in prs:
                return True
        return False

    def _reveal_score(self, c, a):
        view = self._view(c)
        hand = view.get("partner_hand") or []
        pk = view.get("partner_card_knowledge") or []
        fw = self._fireworks(view)
        at = a.get("action_type")
        score = 0.0
        for i, card in enumerate(hand):
            if not isinstance(card, dict):
                continue
            color = card.get("color")
            rank = card.get("rank")
            if at == "REVEAL_COLOR":
                match = color == a.get("color")
            elif at == "REVEAL_RANK":
                match = rank == a.get("rank")
            else:
                match = False
            if not match:
                continue
            f = fw.get(color, 0)
            playable = f < 5 and rank == f
            k = pk[i] if i < len(pk) else {}
            kcol = self._known_color(k)
            krank = self._known_rank(k)
            known_playable = (kcol == color and krank == rank)
            if playable:
                if not known_playable:
                    score += 6.0
            else:
                if self._knowledge_can_be_playable(k, fw):
                    score += 1.0
                if f >= 5 or (rank is not None and rank < f):
                    score += 0.5
        return score

    def suggest(self, c, rows):
        actions = self._actions(rows)
        if not actions:
            return None
        view = self._view(c)

        for a in actions:
            if self._is_safe_play(c, a):
                return a

        discards = [a for a in actions if a.get("action_type") == "DISCARD"]
        for a in discards:
            if self._is_safe_discard(c, a):
                return a

        tokens = view.get("information_tokens", 0)
        reveals = [a for a in actions if a.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK")]
        if reveals and tokens > 0:
            best = reveals[0]
            best_score = self._reveal_score(c, best)
            for a in reveals[1:]:
                s = self._reveal_score(c, a)
                if s > best_score:
                    best = a
                    best_score = s
            return best

        if discards:
            best = discards[0]
            best_risk = self._discard_risk(c, best)
            for a in discards[1:]:
                r = self._discard_risk(c, a)
                if r < best_risk:
                    best = a
                    best_risk = r
            return best

        plays = [a for a in actions if a.get("action_type") == "PLAY"]
        if plays:
            best = plays[0]
            best_prob = self._play_prob(c, best)
            for a in plays[1:]:
                p = self._play_prob(c, a)
                if p > best_prob:
                    best = a
                    best_prob = p
            return best

        if hasattr(self, "choose_fallback"):
            return self.choose_fallback(self.fallback, c, rows)
        return actions[0]

    def fallback(self, c, rows):
        actions = self._actions(rows)
        if not actions:
            return None
        discards = [a for a in actions if a.get("action_type") == "DISCARD"]
        if discards:
            best = discards[0]
            best_risk = self._discard_risk(c, best)
            for a in discards[1:]:
                r = self._discard_risk(c, a)
                if r < best_risk:
                    best = a
                    best_risk = r
            return best
        reveals = [a for a in actions if a.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK")]
        if reveals:
            best = reveals[0]
            best_score = self._reveal_score(c, best)
            for a in reveals[1:]:
                s = self._reveal_score(c, a)
                if s > best_score:
                    best = a
                    best_score = s
            return best
        plays = [a for a in actions if a.get("action_type") == "PLAY"]
        if plays:
            best = plays[0]
            best_prob = self._play_prob(c, best)
            for a in plays[1:]:
                p = self._play_prob(c, a)
                if p > best_prob:
                    best = a
                    best_prob = p
            return best
        return actions[0]
