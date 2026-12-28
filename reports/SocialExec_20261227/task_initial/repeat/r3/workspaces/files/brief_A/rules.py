class Rules(Program):
    def _a(self, row):
        return row["action"] if isinstance(row, dict) and "action" in row else row

    def _safe(self, c, idx):
        try:
            k = c.view["own_card_knowledge"][idx]
        except Exception:
            return False
        col = k.get("color")
        colors = [col] if col else (k.get("plausible_colors") or [])
        rr = k.get("rank")
        ranks = [rr] if rr is not None else (k.get("plausible_ranks") or [])
        if not colors or not ranks:
            return False
        fw = c.view.get("fireworks", {})
        for x in colors:
            if x not in fw or fw[x] >= 5:
                return False
            for r in ranks:
                if r != fw[x]:
                    return False
        return True

    def _hint_score(self, c, a):
        ph = c.view.get("partner_hand") or []
        fw = c.view.get("fireworks", {})
        t = a.get("action_type")
        matched = 0
        playable = 0
        for card in ph:
            ok = (t == "REVEAL_COLOR" and card.get("color") == a.get("color")) or \
                 (t == "REVEAL_RANK" and card.get("rank") == a.get("rank"))
            if ok:
                matched += 1
                col = card.get("color")
                rr = card.get("rank")
                if col in fw and fw[col] == rr and fw[col] < 5:
                    playable += 1
        if matched == 0:
            return -1
        return playable * 10 - matched

    def _discard_score(self, c, idx):
        try:
            k = c.view.get("own_card_knowledge", [])[idx]
        except Exception:
            k = {}
        fw = c.view.get("fireworks", {})
        col = k.get("color")
        rr = k.get("rank")
        if col is not None:
            if fw.get(col, 0) >= 5:
                return 0
            if rr is not None and rr < fw.get(col, 0):
                return 0
        if col is None and rr is None:
            return 1
        if col is not None and rr is not None:
            if rr > fw.get(col, 0):
                return 3
            if rr == fw.get(col, 0):
                return 4
        if rr is not None:
            colors = k.get("plausible_colors") or []
            if colors and all(rr < fw.get(x, 0) for x in colors):
                return 0
        return 1

    def fallback(self, c, rows):
        return self._a(rows[0]) if rows else None

    def suggest(self, c, rows):
        if not rows:
            return None
        actions = [(r, self._a(r)) for r in rows]
        for r, a in actions:
            if a.get("action_type") == "PLAY" and self._safe(c, a.get("card_index")):
                return a
        best = None
        best_score = -1
        if c.view.get("information_tokens", 0) > 0:
            for r, a in actions:
                if a.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK"):
                    sc = self._hint_score(c, a)
                    if sc > best_score:
                        best_score = sc
                        best = a
            if best is not None and best_score > 0:
                return best
        best = None
        best_score = 999
        for r, a in actions:
            if a.get("action_type") == "DISCARD":
                sc = self._discard_score(c, a.get("card_index"))
                if sc < best_score:
                    best_score = sc
                    best = a
        if best is not None:
            return best
        for r, a in actions:
            if a.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK"):
                return a
        return choose_fallback(self.fallback, c, rows)
