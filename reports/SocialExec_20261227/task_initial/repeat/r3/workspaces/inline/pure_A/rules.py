class Rules(Program):
    def _val(self, obj, name, default=None):
        if isinstance(obj, dict):
            return obj.get(name, default)
        return getattr(obj, name, default)

    def _row_action(self, row):
        if isinstance(row, dict):
            if "action" in row and isinstance(row.get("action"), dict):
                return row["action"]
            if "action_type" in row:
                return row
        return None

    def _ensure_rows(self, rows, c):
        if rows:
            return list(rows)
        res = []
        space = self._val(c, "space", None)
        if space:
            for x in space:
                if isinstance(x, dict) and "action" in x and isinstance(x.get("action"), dict):
                    res.append(x)
                elif isinstance(x, dict):
                    res.append({"action": x})
        if not res:
            v = self._val(c, "view", c)
            lm = self._val(v, "legal_moves", None)
            if lm:
                for x in lm:
                    if isinstance(x, dict) and "action" in x and isinstance(x.get("action"), dict):
                        res.append(x)
                    elif isinstance(x, dict):
                        res.append({"action": x})
        return res

    def _constraints(self, k):
        if not isinstance(k, dict):
            return (["R", "Y", "G", "W", "B"], [0, 1, 2, 3, 4])
        color = k.get("color")
        if color is not None:
            colors = [color]
        else:
            pc = k.get("plausible_colors")
            colors = list(pc) if pc else ["R", "Y", "G", "W", "B"]
        rank = k.get("rank")
        if rank is not None:
            ranks = [rank]
        else:
            pr = k.get("plausible_ranks")
            ranks = list(pr) if pr else [0, 1, 2, 3, 4]
        return colors, ranks

    def _safe_constraints(self, colors, ranks, fw):
        if not colors or not ranks:
            return False
        for col in colors:
            prog = fw.get(col, 0)
            for r in ranks:
                if r != prog:
                    return False
        return True

    def _safe_knowledge(self, k, fw):
        if not isinstance(k, dict):
            return False
        colors, ranks = self._constraints(k)
        return self._safe_constraints(colors, ranks, fw)

    def _play_priority(self, k, fw):
        colors, ranks = self._constraints(k)
        complete = 0
        if len(ranks) == 1 and ranks[0] == 4:
            for col in colors:
                if fw.get(col, 0) == 4:
                    complete = 1
                    break
        return 0 if complete else 1

    def _prompt_gain(self, action, v):
        at = str(action.get("action_type", "")).upper()
        if at not in ("REVEAL_COLOR", "REVEAL_RANK"):
            return -1
        ph = self._val(v, "partner_hand", []) or []
        if not ph:
            return 0
        pk = self._val(v, "partner_card_knowledge", []) or []
        fw = self._val(v, "fireworks", {}) or {}
        before_safe = 0
        after_safe = 0
        before_info = 0
        after_info = 0
        for i, card in enumerate(ph):
            if not isinstance(card, dict):
                continue
            k = pk[i] if i < len(pk) and isinstance(pk[i], dict) else {}
            colors, ranks = self._constraints(k)
            bc = len(colors)
            br = len(ranks)
            before_info += bc * br
            if self._safe_constraints(colors, ranks, fw):
                before_safe += 1
            colors2 = list(colors)
            ranks2 = list(ranks)
            if at == "REVEAL_COLOR":
                x = action.get("color")
                actual = card.get("color")
                if actual == x:
                    if x in colors2:
                        colors2 = [x]
                else:
                    colors2 = [c for c in colors2 if c != x]
                    if not colors2:
                        colors2 = colors
            else:
                x = action.get("rank")
                actual = card.get("rank")
                if actual == x:
                    if x in ranks2:
                        ranks2 = [x]
                else:
                    ranks2 = [r for r in ranks2 if r != x]
                    if not ranks2:
                        ranks2 = ranks
            after_info += len(colors2) * len(ranks2)
            if self._safe_constraints(colors2, ranks2, fw):
                after_safe += 1
        safe_gain = after_safe - before_safe
        info_gain = before_info - after_info
        return safe_gain * 100 + info_gain * 0.1

    def _keep_value(self, k, fw):
        colors, ranks = self._constraints(k)
        total = 0.0
        n = 0
        for col in colors:
            prog = fw.get(col, 0)
            for r in ranks:
                if prog >= 5:
                    val = 0.0
                elif r < prog:
                    val = 0.0
                elif r == prog:
                    val = 10.0
                else:
                    diff = r - prog
                    val = max(1.0, 5.0 - diff * 0.8)
                total += val
                n += 1
        if n == 0:
            return 5.0
        return total / n

    def _discard_keep_score(self, idx, own, fw):
        if own and 0 <= idx < len(own):
            return self._keep_value(own[idx], fw)
        return 5.0

    def fallback(self, c, rows):
        raw = self._ensure_rows(rows, c)
        if not raw:
            return None
        acts = []
        for row in raw:
            a = self._row_action(row)
            if isinstance(a, dict):
                acts.append(a)
        if not acts:
            return None
        for a in acts:
            if str(a.get("action_type", "")).upper() == "DISCARD":
                return a
        for a in acts:
            if str(a.get("action_type", "")).upper() in ("REVEAL_COLOR", "REVEAL_RANK"):
                return a
        for a in acts:
            if str(a.get("action_type", "")).upper() == "PLAY":
                return a
        return acts[0]

    def _choose_fallback(self, c, remaining):
        if not remaining:
            return None
        if hasattr(self, "choose_fallback"):
            try:
                res = self.choose_fallback(self.fallback, c, remaining)
                if res is not None:
                    return res
            except Exception:
                pass
        return self.fallback(c, remaining)

    def suggest(self, c, rows):
        raw = self._ensure_rows(rows, c)
        if not raw:
            return None
        v = self._val(c, "view", c)
        fw = self._val(v, "fireworks", {}) or {}
        info = self._val(v, "information_tokens", 0)
        life = self._val(v, "life_tokens", 3)
        own = self._val(v, "own_card_knowledge", []) or []
        actions = []
        for row in raw:
            a = self._row_action(row)
            if isinstance(a, dict):
                actions.append((row, a))
        if not actions:
            return None

        play_safe = []
        for row, a in actions:
            at = str(a.get("action_type", "")).upper()
            if at != "PLAY":
                continue
            idx = a.get("card_index")
            if isinstance(idx, int) and 0 <= idx < len(own):
                if self._safe_knowledge(own[idx], fw):
                    pr = self._play_priority(own[idx], fw)
                    play_safe.append((pr, idx, row, a))
        if play_safe:
            play_safe.sort(key=lambda x: (x[0], x[1]))
            return play_safe[0][3]

        best_prompt = None
        best_gain = -1
        for row, a in actions:
            at = str(a.get("action_type", "")).upper()
            if at in ("REVEAL_COLOR", "REVEAL_RANK"):
                g = self._prompt_gain(a, v)
                if g > best_gain:
                    best_gain = g
                    best_prompt = (row, a)
        if best_prompt is not None and info > 0 and best_gain > 0:
            return best_prompt[1]
        if best_prompt is not None and info >= 8:
            return best_prompt[1]

        discard_cands = []
        for row, a in actions:
            at = str(a.get("action_type", "")).upper()
            if at == "DISCARD":
                idx = a.get("card_index")
                if isinstance(idx, int):
                    sc = self._discard_keep_score(idx, own, fw)
                    discard_cands.append((sc, idx, row, a))
        if discard_cands:
            discard_cands.sort(key=lambda x: (x[0], x[1]))
            return discard_cands[0][3]

        remaining = []
        for row, a in actions:
            at = str(a.get("action_type", "")).upper()
            if at == "PLAY" and life <= 1:
                idx = a.get("card_index")
                is_safe = False
                if isinstance(idx, int) and 0 <= idx < len(own):
                    is_safe = self._safe_knowledge(own[idx], fw)
                if not is_safe:
                    continue
            remaining.append(row)
        if not remaining:
            remaining = raw
        return self._choose_fallback(c, remaining)

    def selftest(self):
        class C:
            pass

        def unknown():
            return {
                "color": None,
                "rank": None,
                "plausible_colors": ["R", "Y", "G", "W", "B"],
                "plausible_ranks": [0, 1, 2, 3, 4],
            }

        c = C()
        c.history = []
        c.space = []

        own1 = [unknown() for _ in range(5)]
        own1[0] = {"color": "R", "rank": 0, "plausible_colors": ["R"], "plausible_ranks": [0]}
        c.view = {
            "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
            "information_tokens": 8,
            "life_tokens": 3,
            "own_card_knowledge": own1,
            "partner_hand": [],
            "partner_card_knowledge": [],
            "legal_moves": [],
        }
        rows1 = [
            {"action": {"action_type": "PLAY", "card_index": 0}},
            {"action": {"action_type": "DISCARD", "card_index": 1}},
        ]
        r1 = self.suggest(c, rows1)
        assert r1 is not None and r1.get("action_type") == "PLAY" and r1.get("card_index") == 0

        own2 = [unknown() for _ in range(5)]
        pk = [unknown() for _ in range(5)]
        pk[0] = {
            "color": None,
            "rank": 0,
            "plausible_colors": ["R", "Y", "G", "W", "B"],
            "plausible_ranks": [0],
        }
        c.view = {
            "fireworks": {"R": 0, "Y": 1, "G": 0, "W": 0, "B": 0},
            "information_tokens": 5,
            "life_tokens": 3,
            "own_card_knowledge": own2,
            "partner_hand": [
                {"color": "R", "rank": 0},
                {"color": "G", "rank": 1},
                {"color": "W", "rank": 1},
                {"color": "Y", "rank": 0},
                {"color": "B", "rank": 2},
            ],
            "partner_card_knowledge": pk,
            "legal_moves": [],
        }
        rows2 = [
            {"action": {"action_type": "REVEAL_COLOR", "color": "R", "target_offset": 1}},
            {"action": {"action_type": "DISCARD", "card_index": 1}},
        ]
        r2 = self.suggest(c, rows2)
        assert r2 is not None and r2.get("action_type") == "REVEAL_COLOR" and r2.get("color") == "R"

        own3 = [unknown() for _ in range(5)]
        c.view = {
            "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
            "information_tokens": 5,
            "life_tokens": 1,
            "own_card_knowledge": own3,
            "partner_hand": [],
            "partner_card_knowledge": [],
            "legal_moves": [],
        }
        rows3 = [
            {"action": {"action_type": "PLAY", "card_index": 0}},
            {"action": {"action_type": "DISCARD", "card_index": 1}},
        ]
        r3 = self.suggest(c, rows3)
        assert r3 is not None and r3.get("action_type") == "DISCARD"

        c.view = {
            "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
            "information_tokens": 0,
            "life_tokens": 3,
            "own_card_knowledge": [unknown() for _ in range(5)],
            "partner_hand": [],
            "partner_card_knowledge": [],
            "legal_moves": [],
        }
        r4 = self.suggest(c, [])
        assert r4 is None

        c.view = {
            "fireworks": {"R": 0, "Y": 0, "G": 0, "W": 0, "B": 0},
            "information_tokens": 8,
            "life_tokens": 3,
            "own_card_knowledge": [unknown() for _ in range(5)],
            "partner_hand": [],
            "partner_card_knowledge": [],
            "legal_moves": [],
        }
        rows5 = [
            {"action": {"action_type": "REVEAL_RANK", "rank": 0, "target_offset": 1}},
            {"action": {"action_type": "PLAY", "card_index": 0}},
        ]
        r5 = self.suggest(c, rows5)
        assert r5 is not None and r5.get("action_type") == "REVEAL_RANK"
