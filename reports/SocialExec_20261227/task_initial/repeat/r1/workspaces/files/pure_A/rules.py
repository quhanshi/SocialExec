class Rules(Program):
    def _view(self, c):
        v = getattr(c, "view", None)
        return v if isinstance(v, dict) else {}

    def _actions_from_rows(self, c, rows):
        actions = []
        for row in rows or []:
            if isinstance(row, dict):
                a = row.get("action", row)
                if isinstance(a, dict) and "action_type" in a:
                    actions.append(a)
        if not actions:
            space = getattr(c, "space", None)
            if not isinstance(space, list):
                v = self._view(c)
                space = v.get("legal_moves")
            if isinstance(space, list):
                for a in space:
                    if isinstance(a, dict) and "action_type" in a:
                        actions.append(a)
        return actions

    def _knowledge_sets(self, k):
        if not isinstance(k, dict):
            return [], []
        cols = k.get("plausible_colors")
        if not cols:
            c0 = k.get("color")
            cols = [c0] if c0 else []
        if k.get("color") is not None:
            cols = [k.get("color")]
        ranks = k.get("plausible_ranks")
        if not ranks:
            r0 = k.get("rank")
            ranks = [r0] if r0 is not None else []
        if k.get("rank") is not None:
            ranks = [k.get("rank")]
        cols = [x for x in cols if x]
        ranks = [x for x in ranks if x is not None]
        return cols, ranks

    def _safe_info(self, c, idx):
        v = self._view(c)
        own = v.get("own_card_knowledge") or []
        if idx is None or idx < 0 or idx >= len(own):
            return False, [], []
        cols, ranks = self._knowledge_sets(own[idx])
        if not cols or not ranks:
            return False, cols, ranks
        fw = v.get("fireworks") or {}
        for col in cols:
            if col not in fw:
                return False, cols, ranks
            for r in ranks:
                if r != fw.get(col):
                    return False, cols, ranks
        return True, cols, ranks

    def _count_known_safe(self, cols_list, ranks_list, fw):
        cnt = 0
        for cols, ranks in zip(cols_list, ranks_list):
            if not cols or not ranks:
                continue
            ok = True
            for col in cols:
                if col not in fw:
                    ok = False
                    break
                for r in ranks:
                    if r != fw.get(col):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                cnt += 1
        return cnt

    def _hint_score(self, c, action):
        v = self._view(c)
        hand = v.get("partner_hand") or []
        pknow = v.get("partner_card_knowledge") or []
        fw = v.get("fireworks") or {}
        if not hand:
            return -1
        at = action.get("action_type")
        if at not in ("REVEAL_COLOR", "REVEAL_RANK"):
            return -1

        cols_list = []
        ranks_list = []
        for i in range(len(hand)):
            k = pknow[i] if i < len(pknow) else {}
            cols, ranks = self._knowledge_sets(k)
            cols_list.append(set(cols))
            ranks_list.append(set(ranks))

        pre_safe = self._count_known_safe(cols_list, ranks_list, fw)
        matched = 0
        new_info = 0

        if at == "REVEAL_COLOR":
            target_col = action.get("color")
            if not target_col:
                return -1
            for i, card in enumerate(hand):
                actual = card.get("color") if isinstance(card, dict) else None
                old_size = len(cols_list[i])
                if actual == target_col:
                    matched += 1
                    cols_list[i] &= {target_col}
                else:
                    cols_list[i].discard(target_col)
                new_info += max(0, old_size - len(cols_list[i]))
        else:
            target_rank = action.get("rank")
            if target_rank is None:
                return -1
            for i, card in enumerate(hand):
                actual = card.get("rank") if isinstance(card, dict) else None
                old_size = len(ranks_list[i])
                if actual == target_rank:
                    matched += 1
                    ranks_list[i] &= {target_rank}
                else:
                    ranks_list[i].discard(target_rank)
                new_info += max(0, old_size - len(ranks_list[i]))

        if matched == 0:
            return -1

        post_safe = self._count_known_safe(cols_list, ranks_list, fw)
        delta = post_safe - pre_safe
        complete_bonus = 0
        for i, card in enumerate(hand):
            if not isinstance(card, dict):
                continue
            cols = cols_list[i]
            ranks = ranks_list[i]
            if not cols or not ranks:
                continue
            ok = True
            for col in cols:
                if col not in fw:
                    ok = False
                    break
                for r in ranks:
                    if r != fw.get(col):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                ac = card.get("color")
                if ac in fw and fw.get(ac) == 4:
                    complete_bonus += 1

        score = delta * 100 + new_info * 2 + complete_bonus * 50 - pre_safe * 30
        if delta <= 0 and new_info <= 0:
            return -1
        return score

    def _discard_score(self, c, idx):
        v = self._view(c)
        own = v.get("own_card_knowledge") or []
        if idx is None or idx < 0 or idx >= len(own):
            return 40
        cols, ranks = self._knowledge_sets(own[idx])
        fw = v.get("fireworks") or {}
        if not cols or not ranks:
            return 60

        all_obsolete = True
        for col in cols:
            cur = fw.get(col, 0)
            for r in ranks:
                if not (r < cur):
                    all_obsolete = False
                    break
            if not all_obsolete:
                break
        if all_obsolete:
            return 220

        all_complete = True
        for col in cols:
            if fw.get(col, 0) < 5:
                all_complete = False
                break
        if all_complete:
            return 200

        score = len(cols) * len(ranks)
        for col in cols:
            cur = fw.get(col, -1)
            for r in ranks:
                if r == cur:
                    score -= 100
                elif r > cur:
                    score -= 20
        if len(cols) == 1 and len(ranks) == 1:
            col = cols[0]
            r = ranks[0]
            cur = fw.get(col, -1)
            if r == cur:
                score -= 200
            elif r > cur:
                score -= 50
            else:
                score += 120
        return score

    def fallback(self, c, rows):
        for row in rows or []:
            if isinstance(row, dict):
                a = row.get("action", row)
                if isinstance(a, dict) and "action_type" in a:
                    return a
        return None

    def _choose(self, c, remaining):
        if not remaining:
            return None
        chooser = getattr(self, "choose_fallback", None)
        if chooser is not None:
            try:
                res = chooser(self.fallback, c, remaining)
                if isinstance(res, dict) and "action_type" in res:
                    return res
                if isinstance(res, dict) and isinstance(res.get("action"), dict):
                    return res.get("action")
            except Exception:
                pass
        return self.fallback(c, remaining)

    def suggest(self, c, rows):
        actions = self._actions_from_rows(c, rows)
        if not actions:
            return None
        v = self._view(c)
        fw = v.get("fireworks") or {}

        safe_plays = []
        for a in actions:
            if a.get("action_type") != "PLAY":
                continue
            idx = a.get("card_index")
            ok, cols, ranks = self._safe_info(c, idx)
            if ok:
                col = cols[0]
                r = ranks[0]
                cur = fw.get(col, 0)
                score = (1000 if cur == 4 else 0) + cur * 10 - (idx if idx is not None else 0)
                safe_plays.append((score, a))
        if safe_plays:
            safe_plays.sort(key=lambda x: x[0], reverse=True)
            return safe_plays[0][1]

        tokens = v.get("information_tokens", 0)
        if tokens and tokens > 0:
            hint_candidates = []
            for a in actions:
                if a.get("action_type") in ("REVEAL_COLOR", "REVEAL_RANK"):
                    s = self._hint_score(c, a)
                    if s > 0:
                        hint_candidates.append((s, a))
            if hint_candidates:
                hint_candidates.sort(key=lambda x: x[0], reverse=True)
                return hint_candidates[0][1]

        discard_candidates = []
        for a in actions:
            if a.get("action_type") == "DISCARD":
                idx = a.get("card_index")
                s = self._discard_score(c, idx)
                discard_candidates.append((s, a))
        if discard_candidates:
            discard_candidates.sort(key=lambda x: x[0], reverse=True)
            return discard_candidates[0][1]

        return self._choose(c, actions)
