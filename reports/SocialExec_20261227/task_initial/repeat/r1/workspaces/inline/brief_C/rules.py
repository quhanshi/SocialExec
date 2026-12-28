class Rules(Program):
    COLORS = ["R", "Y", "G", "W", "B"]
    RANKS = [0, 1, 2, 3, 4]

    def _act(self, r):
        if isinstance(r, dict) and isinstance(r.get("action"), dict):
            return r["action"]
        return r if isinstance(r, dict) else {}

    def _cols(self, k):
        cs = k.get("plausible_colors") if isinstance(k, dict) else None
        return list(cs) if cs else list(self.COLORS)

    def _ranks(self, k):
        rs = k.get("plausible_ranks") if isinstance(k, dict) else None
        return list(rs) if rs else list(self.RANKS)

    def _safe_play(self, k, fw):
        cs, rs = self._cols(k), self._ranks(k)
        return all(int(fw.get(c, 0)) == r for c in cs for r in rs)

    def _frac(self, k, fw, pred):
        cs, rs = self._cols(k), self._ranks(k)
        tot = len(cs) * len(rs)
        if tot == 0:
            return 0.0
        hit = sum(1 for c in cs for r in rs if pred(int(fw.get(c, 0)), r))
        return hit / float(tot)

    def _hint_knowledge(self, v, a):
        ph = v.get("partner_hand") or []
        pk = v.get("partner_card_knowledge") or []
        out = []
        for i in range(len(ph)):
            k = pk[i] if i < len(pk) else {}
            cs, rs = self._cols(k), self._ranks(k)
            card = ph[i] or {}
            if a.get("action_type") == "REVEAL_COLOR":
                col = a.get("color")
                if card.get("color") == col:
                    cs = [col]
                else:
                    cs = [x for x in cs if x != col]
                    if not cs:
                        cs = [card.get("color")] if card.get("color") else list(self.COLORS)
            else:
                r = a.get("rank")
                if card.get("rank") == r:
                    rs = [r]
                else:
                    rs = [x for x in rs if x != r]
                    if not rs:
                        cr = card.get("rank")
                        rs = [cr] if cr is not None else list(self.RANKS)
            out.append({"color": None, "rank": None,
                        "plausible_colors": cs, "plausible_ranks": rs})
        return out

    def _new_safe(self, c, a):
        v = c.view
        fw = v.get("fireworks") or {}
        before = v.get("partner_card_knowledge") or []
        after = self._hint_knowledge(v, a)
        n = 0
        for i, k in enumerate(after):
            b = before[i] if i < len(before) else {}
            if self._safe_play(k, fw) and not self._safe_play(b, fw):
                n += 1
        return n

    def _score(self, c, a):
        v = c.view
        fw = v.get("fireworks") or {}
        t = a.get("action_type")
        toks = int(v.get("information_tokens") or 0)
        lv = v.get("life_tokens")
        misses = max(0, 3 - (3 if lv is None else int(lv)))
        if t in ("PLAY", "DISCARD"):
            ks = v.get("own_card_knowledge") or []
            i = a.get("card_index")
            k = ks[i] if isinstance(i, int) and 0 <= i < len(ks) else {}
            if t == "PLAY":
                if self._safe_play(k, fw):
                    return 1000
                p = self._frac(k, fw, lambda f, r: r == f)
                if misses >= 2:
                    return -1000
                if p >= 0.75:
                    return 40
                if p >= 0.5 and misses == 0:
                    return 10
                return -200
            d = self._frac(k, fw, lambda f, r: r < f)
            if d >= 1.0:
                return 60
            return 30 - 60 * (1 - d)
        if t in ("REVEAL_COLOR", "REVEAL_RANK"):
            if toks <= 0:
                return -500
            n = self._new_safe(c, a)
            s = 200 * n - 30
            if toks <= 1 and n == 0:
                s = -120
            return s
        return -100

    def suggest(self, c, rows):
        rows = list(rows or [])
        if not rows:
            return None
        scored = [(self._score(c, self._act(r)), r) for r in rows]
        best = max(s for s, _ in scored)
        top = [r for s, r in scored if s == best]
        if best > 0 and len(top) == 1:
            return self._act(top[0])
        remaining = top if best > 0 else rows
        if not remaining:
            remaining = rows
        return choose_fallback(self.fallback, c, remaining)

    def fallback(self, c, rows):
        rows = list(rows or [])
        if not rows:
            return None
        prio = {"PLAY": 0, "DISCARD": 1, "REVEAL_COLOR": 2, "REVEAL_RANK": 3}

        def key(pair):
            i, r = pair
            a = self._act(r)
            return (-self._score(c, a), prio.get(a.get("action_type"), 9), i)

        _, r = min(enumerate(rows), key=key)
        return self._act(r)

    def selftest(self):
        class C:
            pass

        def mk(legal, fw, own, ph, pk, toks=6, lives=3):
            c = C()
            c.view = {"fireworks": fw, "information_tokens": toks, "life_tokens": lives,
                      "deck_size": 12, "discard_pile": [], "own_card_knowledge": own,
                      "partner_card_knowledge": pk, "partner_hand": ph,
                      "legal_moves": legal}
            c.history = []
            c.space = legal
            return c

        def rows(legal):
            return [{"action": a} for a in legal]

        unk = {"color": None, "rank": None,
               "plausible_colors": ["R", "Y", "G", "W", "B"],
               "plausible_ranks": [0, 1, 2, 3, 4]}
        fw0 = {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0}
        ph0 = [{"color": "R", "rank": 0}, {"color": "Y", "rank": 1},
               {"color": "G", "rank": 2}, {"color": "W", "rank": 3},
               {"color": "B", "rank": 4}]
        hand_u = [dict(unk) for _ in range(5)]
        pk_u = [dict(unk) for _ in range(5)]
        plays = [{"action_type": "PLAY", "card_index": i} for i in range(5)]
        discards = [{"action_type": "DISCARD", "card_index": i} for i in range(5)]

        own = [dict(unk) for _ in range(5)]
        own[0] = {"color": "R", "rank": 0, "plausible_colors": ["R"],
                  "plausible_ranks": [0]}
        c = mk(plays + discards, dict(fw0), own, ph0, pk_u, toks=6)
        assert self.suggest(c, rows(plays + discards)) == {"action_type": "PLAY",
                                                         "card_index": 0}

        c = mk(plays + discards, dict(fw0), hand_u, ph0, pk_u, toks=6)
        a = self.suggest(c, rows(plays + discards))
        assert a["action_type"] == "DISCARD", a

        hints = [{"action_type": "REVEAL_RANK", "rank": 0, "target_offset": 1},
                 {"action_type": "REVEAL_RANK", "rank": 1, "target_offset": 1}]
        c = mk(plays + hints, dict(fw0), hand_u, ph0, pk_u, toks=8)
        a = self.suggest(c, rows(plays + hints))
        assert a == {"action_type": "REVEAL_RANK", "rank": 0, "target_offset": 1}, a

        c = mk(plays + discards, dict(fw0), hand_u, ph0, pk_u, toks=5, lives=1)
        a = self.suggest(c, rows(plays + discards))
        assert a["action_type"] == "DISCARD", a

        fw2 = {"R": 2, "Y": 0, "G": 0, "W": 0, "B": 0}
        own2 = [dict(unk) for _ in range(5)]
        own2[0] = {"color": "R", "rank": 0, "plausible_colors": ["R"],
                   "plausible_ranks": [0]}
        c = mk(plays + discards, fw2, own2, ph0, pk_u, toks=6)
        assert self.suggest(c, rows(plays + discards)) == {"action_type": "DISCARD",
                                                         "card_index": 0}

        c = mk(plays, dict(fw0), hand_u, ph0, pk_u, toks=6)
        assert self.fallback(c, rows(plays)) in plays
        assert self.suggest(c, []) is None
        return True
