class Rules(Program):
    def _own(self, c):
        return c.view.get("own_card_knowledge", [])

    def _fire(self, c, color):
        return c.view.get("fireworks", {}).get(color, 0)

    def _sets(self, k):
        color = k.get("color")
        rank = k.get("rank")
        colors = [color] if color else list(k.get("plausible_colors") or [])
        ranks = [rank] if rank is not None else list(k.get("plausible_ranks") or [])
        return colors, ranks

    def _combo_states(self, k):
        colors, ranks = self._sets(k)
        if not colors or not ranks:
            return []
        return [(col, r) for col in colors for r in ranks]

    def _is_safe_play(self, c, idx):
        if idx is None:
            return False
        own = self._own(c)
        if idx < 0 or idx >= len(own):
            return False
        combos = self._combo_states(own[idx])
        if not combos:
            return False
        fw = c.view.get("fireworks", {})
        for col, r in combos:
            cur = fw.get(col, 0)
            if cur >= 5 or cur != r:
                return False
        return True

    def _safe_prob(self, c, idx):
        if idx is None:
            return 0.0
        own = self._own(c)
        if idx < 0 or idx >= len(own):
            return 0.0
        combos = self._combo_states(own[idx])
        if not combos:
            return 0.0
        fw = c.view.get("fireworks", {})
        good = 0
        for col, r in combos:
            cur = fw.get(col, 0)
            if cur < 5 and cur == r:
                good += 1
        return float(good) / len(combos)

    def _useless(self, c, idx):
        if idx is None:
            return False
        own = self._own(c)
        if idx < 0 or idx >= len(own):
            return False
        combos = self._combo_states(own[idx])
        if not combos:
            return False
        fw = c.view.get("fireworks", {})
        for col, r in combos:
            cur = fw.get(col, 0)
            if cur < 5 and r >= cur:
                return False
        return True

    def _useful_prob(self, c, idx):
        if idx is None:
            return 0.0
        own = self._own(c)
        if idx < 0 or idx >= len(own):
            return 0.0
        combos = self._combo_states(own[idx])
        if not combos:
            return 0.0
        fw = c.view.get("fireworks", {})
        good = 0
        for col, r in combos:
            cur = fw.get(col, 0)
            if cur < 5 and r >= cur:
                good += 1
        return float(good) / len(combos)

    def _action_type(self, a):
        return a.get("action_type") or a.get("type")

    def _action_index(self, a):
        return a.get("card_index")

    def _partner_safe_indices(self, c):
        ph = c.view.get("partner_hand", [])
        fw = c.view.get("fireworks", {})
        res = []
        for i, card in enumerate(ph):
            col = card.get("color")
            r = card.get("rank")
            if col is not None and r is not None:
                cur = fw.get(col, 0)
                if cur < 5 and cur == r:
                    res.append(i)
        return res

    def _hint_gain(self, c, a):
        typ = self._action_type(a)
        if typ == "REVEAL_COLOR":
            prop = "color"
            val = a.get("color")
        elif typ == "REVEAL_RANK":
            prop = "rank"
            val = a.get("rank")
        else:
            return None
        ph = c.view.get("partner_hand", [])
        pknow = c.view.get("partner_card_knowledge", [])
        matched = []
        for i, card in enumerate(ph):
            if prop == "color":
                if card.get("color") == val:
                    matched.append(i)
            else:
                if card.get("rank") == val:
                    matched.append(i)
        if not matched:
            return None
        safe_set = set(self._partner_safe_indices(c))
        safe_matched = sum(1 for i in matched if i in safe_set)
        new_info = 0
        for i in matched:
            if i < len(pknow):
                k = pknow[i]
                if prop == "color":
                    if k.get("color") is None:
                        new_info += 1
                else:
                    if k.get("rank") is None:
                        new_info += 1
        return (safe_matched, new_info, -len(matched))

    def _best_hint(self, c, actions):
        best = None
        best_key = None
        for a in actions:
            if self._action_type(a) not in ("REVEAL_COLOR", "REVEAL_RANK"):
                continue
            sc = self._hint_gain(c, a)
            if sc is None:
                continue
            key = (sc[0] > 0, sc[1] > 0, sc[0], sc[1], sc[2])
            if best_key is None or key > best_key:
                best_key = key
                best = a
        return best

    def _pick_play(self, c, actions):
        best = None
        best_key = None
        own = self._own(c)
        fw = c.view.get("fireworks", {})
        for a in actions:
            if self._action_type(a) != "PLAY":
                continue
            idx = self._action_index(a)
            if idx is None:
                continue
            prob = self._safe_prob(c, idx)
            complete = 0
            if 0 <= idx < len(own):
                combos = self._combo_states(own[idx])
                if combos and all(fw.get(col, 0) == 4 and r == 4 for col, r in combos):
                    complete = 1
            key = (self._is_safe_play(c, idx), complete, prob, -idx)
            if best_key is None or key > best_key:
                best_key = key
                best = a
        return best

    def _pick_discard(self, c, actions):
        best = None
        best_key = None
        for a in actions:
            if self._action_type(a) != "DISCARD":
                continue
            idx = self._action_index(a)
            if idx is None:
                continue
            useless = self._useless(c, idx)
            useful_prob = self._useful_prob(c, idx)
            key = (useless, -useful_prob, -idx)
            if best_key is None or key > best_key:
                best_key = key
                best = a
        return best

    def fallback(self, c, rows):
        if not rows:
            return None
        row = rows[0]
        if isinstance(row, dict) and "action" in row:
            return row["action"]
        return row

    def _select(self, c, remaining):
        try:
            return choose_fallback(self.fallback, c, remaining)
        except NameError:
            try:
                return self.choose_fallback(self.fallback, c, remaining)
            except (AttributeError, NameError):
                return self.fallback(c, remaining)

    def suggest(self, c, rows):
        if not rows:
            space = getattr(c, "space", None) or c.view.get("legal_moves", [])
            if not space:
                return None
            rows = [{"action": a} for a in space]
        pairs = []
        for row in rows:
            if isinstance(row, dict):
                a = row.get("action", row)
            else:
                a = row
            if isinstance(a, dict):
                pairs.append((row, a))
        if not pairs:
            return None
        actions = [a for _, a in pairs]
        plays = [a for a in actions if self._action_type(a) == "PLAY"]
        discards = [a for a in actions if self._action_type(a) == "DISCARD"]
        hints = [a for a in actions if self._action_type(a) in ("REVEAL_COLOR", "REVEAL_RANK")]
        safe_plays = [a for a in plays if self._is_safe_play(c, self._action_index(a))]
        if safe_plays:
            best = self._pick_play(c, safe_plays)
            if best is not None:
                return best
        life = c.view.get("life_tokens", 3)
        tokens = c.view.get("information_tokens", 8)
        if discards:
            for a in discards:
                if self._useless(c, self._action_index(a)):
                    return a
            if life <= 1:
                best = self._pick_discard(c, discards)
                if best is not None:
                    return best
        if hints and tokens >= 1:
            best_hint = self._best_hint(c, hints)
            if best_hint is not None:
                sc = self._hint_gain(c, best_hint)
                if sc and sc[0] > 0 and sc[1] > 0:
                    return best_hint
        if discards:
            best = self._pick_discard(c, discards)
            if best is not None:
                return best
        if hints and tokens >= 1:
            best_hint = self._best_hint(c, hints)
            if best_hint is not None:
                return best_hint
        if plays:
            best = self._pick_play(c, plays)
            if best is not None:
                return best
        remaining = [r for r in rows if isinstance(r, dict) and "action" in r] or rows
        return self._select(c, remaining)
