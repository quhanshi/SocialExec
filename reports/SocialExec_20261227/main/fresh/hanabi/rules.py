class Rules(Program):
    def _colors(self):
        return ["R","Y","G","W","B"]

    def _remaining_map(self, view):
        colors = self._colors()
        rc = view.get("rank_copies", [3,2,2,2,1])
        rem = {}
        disc = view.get("discard_pile", [])
        ph = view.get("partner_hand", [])
        fw = view.get("fireworks", {})
        for col in colors:
            done = fw.get(col, 0)
            for r in range(5):
                total = rc[r] if r < len(rc) else 1
                vis = 0
                for card in disc:
                    if card.get("color") == col and card.get("rank") == r:
                        vis += 1
                for card in ph:
                    if card.get("color") == col and card.get("rank") == r:
                        vis += 1
                if r < done:
                    vis += 1
                rem[(col, r)] = total - vis
                if rem[(col, r)] < 0:
                    rem[(col, r)] = 0
        return rem

    def _own_possible(self, view, idx):
        colors = self._colors()
        ks = view.get("own_card_knowledge", [])
        if idx is None or idx < 0 or idx >= len(ks):
            return []
        k = ks[idx]
        cols = k.get("plausible_colors")
        if not cols:
            c0 = k.get("color")
            cols = [c0] if c0 in colors else colors
        ranks = k.get("plausible_ranks")
        if not ranks:
            r0 = k.get("rank")
            ranks = [r0] if isinstance(r0, int) and 0 <= r0 < 5 else [0,1,2,3,4]
        rem = self._remaining_map(view)
        out = []
        for col in cols:
            for r in ranks:
                w = rem.get((col, r), 0)
                if w > 0:
                    out.append((col, r, w))
        if not out:
            for col in cols:
                for r in ranks:
                    out.append((col, r, 1))
        return out

    def _play_prob(self, view, idx):
        poss = self._own_possible(view, idx)
        if not poss:
            return 0.0
        fw = view.get("fireworks", {})
        good = 0
        total = 0
        for col, r, w in poss:
            total += w
            f = fw.get(col, 0)
            if f == r and f < 5:
                good += w
        return float(good) / total if total else 0.0

    def _completion_prob(self, view, idx):
        poss = self._own_possible(view, idx)
        if not poss:
            return 0.0
        fw = view.get("fireworks", {})
        good = 0
        total = 0
        for col, r, w in poss:
            total += w
            f = fw.get(col, 0)
            if f == r and f == 4:
                good += w
        return float(good) / total if total else 0.0

    def _discard_risk(self, view, idx):
        poss = self._own_possible(view, idx)
        if not poss:
            return 5.0
        fw = view.get("fireworks", {})
        s = 0.0
        total = 0
        for col, r, w in poss:
            f = fw.get(col, 0)
            if r < f:
                val = 0.0
            elif f < 5 and r == f:
                val = 10.0
            elif f < 5 and r > f:
                val = 1.0 + (r - f) * 0.7
            else:
                val = 0.0
            s += val * w
            total += w
        return s / total if total else 5.0

    def _constraints_after_hint(self, k, actual, act):
        colors = self._colors()
        cols = k.get("plausible_colors")
        if not cols:
            c0 = k.get("color")
            cols = [c0] if c0 in colors else colors
        ranks = k.get("plausible_ranks")
        if not ranks:
            r0 = k.get("rank")
            ranks = [r0] if isinstance(r0, int) and 0 <= r0 < 5 else [0,1,2,3,4]
        cols = list(cols)
        ranks = list(ranks)
        if act is not None:
            t = act.get("action_type")
            if t == "REVEAL_COLOR":
                hc = act.get("color")
                if actual.get("color") == hc:
                    cols = [hc]
                else:
                    cols = [c for c in cols if c != hc]
            elif t == "REVEAL_RANK":
                hr = act.get("rank")
                if actual.get("rank") == hr:
                    ranks = [hr]
                else:
                    ranks = [r for r in ranks if r != hr]
        if not cols:
            cols = list(colors)
        if not ranks:
            ranks = [0,1,2,3,4]
        return cols, ranks

    def _hint_score(self, view, act):
        fw = view.get("fireworks", {})
        ph = view.get("partner_hand", [])
        pk = view.get("partner_card_knowledge", [])
        score = 0.0
        matched = 0
        t = act.get("action_type")
        for j in range(len(ph)):
            actual = ph[j]
            k = pk[j] if j < len(pk) else {}
            cols0, ranks0 = self._constraints_after_hint(k, actual, None)
            cols1, ranks1 = self._constraints_after_hint(k, actual, act)
            before = len(cols0) * len(ranks0)
            after = len(cols1) * len(ranks1)
            score += (before - after) * 0.8
            if t == "REVEAL_COLOR" and actual.get("color") == act.get("color"):
                matched += 1
            elif t == "REVEAL_RANK" and actual.get("rank") == act.get("rank"):
                matched += 1
            if len(cols1) == 1 and len(ranks1) == 1:
                col = cols1[0]
                r = ranks1[0]
                f = fw.get(col, 0)
                if f == r and f < 5:
                    already = False
                    if len(cols0) == 1 and len(ranks0) == 1:
                        f0 = fw.get(cols0[0], 0)
                        if f0 == ranks0[0] and f0 < 5:
                            already = True
                    if not already:
                        score += 25.0
                    ac = actual.get("color")
                    ar = actual.get("rank")
                    af = fw.get(ac, 0)
                    if ar == af and af < 5:
                        score += 4.0
        if matched == 0:
            score -= 200.0
        return score

    def _partner_known_playable(self, view, act=None):
        fw = view.get("fireworks", {})
        ph = view.get("partner_hand", [])
        pk = view.get("partner_card_knowledge", [])
        cnt = 0
        for j in range(len(ph)):
            k = pk[j] if j < len(pk) else {}
            cols, ranks = self._constraints_after_hint(k, ph[j], act)
            if len(cols) == 1 and len(ranks) == 1:
                col = cols[0]
                r = ranks[0]
                f = fw.get(col, 0)
                if f == r and f < 5:
                    cnt += 1
        return cnt

    def _prob_from_constraints(self, cols, ranks, fw):
        if not cols or not ranks:
            return 0.0
        total = len(cols) * len(ranks)
        good = 0
        for col in cols:
            f = fw.get(col, 0)
            for r in ranks:
                if f == r and f < 5:
                    good += 1
        return float(good) / total if total else 0.0

    def _score_action(self, c, act):
        view = c.view
        if not isinstance(act, dict):
            return -1000.0
        t = act.get("action_type")
        if t == "PLAY":
            idx = act.get("card_index")
            p = self._play_prob(view, idx)
            comp = self._completion_prob(view, idx)
            life = view.get("life_tokens", 3)
            if life <= 1:
                risk = 80.0
                th = 0.88
            elif life == 2:
                risk = 50.0
                th = 0.72
            else:
                risk = 30.0
                th = 0.58
            score = p * 100.0 - (1.0 - p) * risk + p * comp * 8.0
            if p < th:
                score -= (th - p) * 250.0
            if view.get("deck_size", 0) == 0 and p < 0.95:
                score -= 20.0
            return score
        if t == "DISCARD":
            idx = act.get("card_index")
            risk = self._discard_risk(view, idx)
            tok = view.get("information_tokens", 0)
            score = 25.0 + (8 - tok) * 3.0 - risk * 4.0
            if tok >= 8:
                score -= 200.0
            return score
        if t == "REVEAL_COLOR" or t == "REVEAL_RANK":
            hs = self._hint_score(view, act)
            tok = view.get("information_tokens", 0)
            score = hs * 0.6 + 8.0
            if tok >= 5:
                score += 8.0
            elif tok <= 1:
                score -= 25.0
            elif tok == 2:
                score -= 8.0
            if tok <= 0:
                score -= 200.0
            if self._partner_known_playable(view, None) > 0:
                score -= 10.0
            return score
        return -1000.0

    def _choose(self, c, rows, fallback=False):
        best = None
        best_score = None
        best_key = None
        for row in rows:
            if not isinstance(row, dict):
                continue
            act = row.get("action")
            if act is None:
                continue
            sc = self._score_action(c, act)
            key = str(act)
            if best is None or sc > best_score or (sc == best_score and key > best_key):
                best = act
                best_score = sc
                best_key = key
        if best is not None:
            return best
        for row in rows:
            if isinstance(row, dict) and "action" in row:
                return row["action"]
        return None

    def suggest(self, c, rows):
        return self._choose(c, rows, False)

    def fallback(self, c, rows):
        return self._choose(c, rows, True)

    def forecast(self, c, move):
        view = c.view
        if view.get("life_tokens", 3) <= 0:
            return 0.0
        fw = dict(view.get("fireworks", {}))
        ph = view.get("partner_hand", [])
        pk = view.get("partner_card_knowledge", [])
        t = move.get("action_type") if isinstance(move, dict) else None
        if t == "PLAY":
            idx = move.get("card_index")
            ks = view.get("own_card_knowledge", [])
            if isinstance(idx, int) and 0 <= idx < len(ks):
                k = ks[idx]
                cols, ranks = self._constraints_after_hint(k, {}, None)
                if len(cols) == 1 and len(ranks) == 1:
                    col = cols[0]
                    r = ranks[0]
                    if fw.get(col, 0) == r and fw.get(col, 0) < 5:
                        fw[col] = fw.get(col, 0) + 1
        hint_act = move if t in ("REVEAL_COLOR", "REVEAL_RANK") else None
        if not ph:
            return 0.0
        safe = 0
        maxp = 0.0
        for j in range(len(ph)):
            k = pk[j] if j < len(pk) else {}
            cols, ranks = self._constraints_after_hint(k, ph[j], hint_act)
            if len(cols) == 1 and len(ranks) == 1:
                col = cols[0]
                r = ranks[0]
                if fw.get(col, 0) == r and fw.get(col, 0) < 5:
                    safe += 1
            p = self._prob_from_constraints(cols, ranks, fw)
            if p > maxp:
                maxp = p
        if safe > 0:
            base = 0.85
        elif maxp >= 0.75:
            base = 0.6
        elif maxp >= 0.5:
            base = 0.38
        elif maxp > 0:
            base = 0.2
        else:
            base = 0.1
        life = view.get("life_tokens", 3)
        if life <= 1 and safe == 0:
            base *= 0.5
        tok = view.get("information_tokens", 0)
        if tok == 0 and safe == 0:
            base *= 0.7
        if view.get("deck_size", 0) == 0 and safe == 0:
            base *= 0.8
        if base > 1.0:
            base = 1.0
        if base < 0.0:
            base = 0.0
        return base

    def check_candidate(self, view, move):
        if not isinstance(move, dict):
            return "动作不是对象"
        t = move.get("action_type")
        colors = self._colors()
        ph = view.get("partner_hand", [])
        if t == "PLAY" or t == "DISCARD":
            idx = move.get("card_index")
            own_len = len(view.get("own_card_knowledge", []))
            if not isinstance(idx, int) or idx < 0 or idx >= own_len:
                return "卡牌索引超出本方手牌范围"
            if t == "DISCARD" and view.get("information_tokens", 0) >= 8:
                return "信息 token 已满，不能弃牌"
        elif t == "REVEAL_COLOR":
            col = move.get("color")
            if col not in colors:
                return "提示颜色不在合法颜色集合"
            if move.get("target_offset") != 1:
                return "提示目标偏移必须为 1"
            if view.get("information_tokens", 0) <= 0:
                return "信息 token 不足，不能提示"
            if isinstance(ph, list):
                if len(ph) == 0:
                    return "伙伴手牌为空，提示不合法"
                ok = False
                for card in ph:
                    if card.get("color") == col:
                        ok = True
                        break
                if not ok:
                    return "伙伴手牌中没有该颜色，提示不合法"
        elif t == "REVEAL_RANK":
            r = move.get("rank")
            if not isinstance(r, int) or r < 0 or r > 4:
                return "提示点数不在 0..4 范围"
            if move.get("target_offset") != 1:
                return "提示目标偏移必须为 1"
            if view.get("information_tokens", 0) <= 0:
                return "信息 token 不足，不能提示"
            if isinstance(ph, list):
                if len(ph) == 0:
                    return "伙伴手牌为空，提示不合法"
                ok = False
                for card in ph:
                    if card.get("rank") == r:
                        ok = True
                        break
                if not ok:
                    return "伙伴手牌中没有该点数，提示不合法"
        else:
            return "未知动作类型"
        legal = view.get("legal_moves")
        if legal is not None:
            found = False
            for a in legal:
                if a == move:
                    found = True
                    break
            if not found:
                return "动作不在当前合法动作列表中"
        return None

    def review(self, view, move):
        return False
