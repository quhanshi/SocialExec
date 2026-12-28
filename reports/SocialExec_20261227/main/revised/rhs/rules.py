class Rules(Program):
    def _extract_history(self, view):
        hist = view.get('round_history', []) or []
        my = []
        opp = []
        for item in hist:
            if isinstance(item, dict):
                m = item.get('my_choice', None)
                o = item.get('opponent_choice', None)
            else:
                if item is not None and len(item) >= 3:
                    m = item[1]
                    o = item[2]
                else:
                    continue
            if o not in (0, 1):
                continue
            if m not in (0, 1):
                m = 0
            my.append(m)
            opp.append(o)
        return my, opp

    def _period_p(self, opp, n):
        if n < 3:
            return 0.5
        best_p = 0.5
        best_score = -1.0
        max_l = min(6, n - 1)
        for L in range(1, max_l + 1):
            start = n - 12
            if start < L:
                start = L
            matches = 0
            total = 0
            for i in range(start, n):
                total += 1
                if opp[i] == opp[i - L]:
                    matches += 1
            if total >= 2:
                acc = (matches + 1.0) / (total + 2.0)
                sc = acc + 0.005 * total
                if sc > best_score:
                    best_score = sc
                    nxt = opp[n - L]
                    if nxt == 1:
                        best_p = acc
                    else:
                        best_p = 1.0 - acc
        return best_p

    def _model_prob(self, mid, my, opp):
        n = len(opp)
        if n == 0:
            return 0.5
        if mid == 0:
            return (sum(opp) + 1.0) / (n + 2.0)
        if mid == 1:
            k = min(8, n)
            rec = opp[-k:]
            return (sum(rec) + 0.5) / (k + 1.0)
        if mid == 2 or mid == 3:
            last_o = opp[-1]
            start = 0 if mid == 2 else max(0, n - 13)
            cnt = 0
            ones = 0
            for i in range(start, n - 1):
                if opp[i] == last_o:
                    cnt += 1
                    ones += opp[i + 1]
            if cnt > 0:
                return (ones + 0.5) / (cnt + 1.0)
            return 0.5
        if mid == 4 or mid == 5:
            last_m = my[-1] if len(my) > 0 else 0
            start = 0 if mid == 4 else max(0, n - 13)
            cnt = 0
            ones = 0
            for i in range(start, n - 1):
                if i < len(my) and my[i] == last_m:
                    cnt += 1
                    ones += opp[i + 1]
            if cnt > 0:
                return (ones + 0.5) / (cnt + 1.0)
            return 0.5
        if mid == 6:
            if n < 2:
                return 0.5
            a = opp[-2]
            b = opp[-1]
            cnt = 0
            ones = 0
            for i in range(0, n - 2):
                if opp[i] == a and opp[i + 1] == b:
                    cnt += 1
                    ones += opp[i + 2]
            if cnt > 0:
                return (ones + 0.5) / (cnt + 1.0)
            return 0.5
        if mid == 7:
            return self._period_p(opp, n)
        return 0.5

    def _predict_opp1(self, my, opp):
        n = len(opp)
        if n == 0:
            return 0.5
        base = [0.7, 0.9, 1.0, 0.8, 1.0, 0.8, 0.8, 1.2]
        start = n - 16
        if start < 1:
            start = 1
        p_sum = 0.0
        w_sum = 0.0
        for mid in range(8):
            score = 0.0
            for i in range(start, n):
                pm = self._model_prob(mid, my[:i], opp[:i])
                y = opp[i]
                if y == 1:
                    score += pm - 0.5
                else:
                    score += (1.0 - pm) - 0.5
            factor = 1.0 + 0.5 * score
            if factor < 0.05:
                factor = 0.05
            elif factor > 5.0:
                factor = 5.0
            w = base[mid] * factor
            pm_cur = self._model_prob(mid, my, opp)
            p_sum += w * pm_cur
            w_sum += w
        if w_sum <= 0.0:
            return 0.5
        p = p_sum / w_sum
        if p < 0.0:
            p = 0.0
        elif p > 1.0:
            p = 1.0
        return p

    def _hash01(self, c, salt):
        v = c.view
        r = v.get('round_no', v.get('round', 0))
        pay = v.get('cumulative_payoff', 0)
        hist = v.get('round_history', [])
        n = len(hist) if hist is not None else 0
        try:
            r = int(r)
        except Exception:
            r = 0
        try:
            pay = int(pay)
        except Exception:
            pay = 0
        x = (r * 1103515245 + pay * 12345 + n * 97 + salt * 7919) & 0x7fffffff
        x = (x ^ (x >> 13)) & 0x7fffffff
        x = (x * 1274126177) & 0x7fffffff
        x = (x ^ (x >> 16)) & 0x7fffffff
        return x / 2147483648.0

    def suggest(self, c, rows):
        view = c.view
        my, opp = self._extract_history(view)
        p = self._predict_opp1(my, opp)
        n = len(opp)
        role = view.get('role', view.get('seat', 'seeker'))
        if role is None:
            role = 'seeker'
        role_s = str(role).lower()
        d = p - 0.5
        q = 0.5
        if n >= 2 and abs(d) >= 0.06:
            k = min(3.0, 0.4 + n / 4.0)
            if role_s == 'seeker':
                q = 0.5 + k * d
            else:
                q = 0.5 - k * d
            if q < 0.05:
                q = 0.0
            elif q > 0.95:
                q = 1.0
            if q < 0.0:
                q = 0.0
            elif q > 1.0:
                q = 1.0
        h = self._hash01(c, 1 if role_s == 'seeker' else 2)
        action = 1 if h < q else 0
        for row in rows:
            val = row.get('action')
            if isinstance(val, dict):
                code = val.get('action')
            else:
                code = val
            if code == action:
                return val
        for row in rows:
            val = row.get('action')
            if isinstance(val, dict):
                code = val.get('action')
            else:
                code = val
            if code in (0, 1):
                return val
        return rows[0].get('action')

    def fallback(self, c, rows):
        return rows[0].get('action')

    def forecast(self, c, move):
        view = getattr(c, 'view', None)
        if not isinstance(view, dict):
            return 0.5
        try:
            my, opp = self._extract_history(view)
        except Exception:
            return 0.5
        code = None
        if isinstance(move, dict):
            code = move.get('action')
        if code in (0, 1):
            my_in = list(my) + [code]
        else:
            my_in = list(my)
        try:
            p = self._predict_opp1(my_in, opp)
        except Exception:
            return 0.5
        if p is None:
            return 0.5
        if p < 0.0:
            p = 0.0
        elif p > 1.0:
            p = 1.0
        return p

    def check_candidate(self, view, move):
        if not isinstance(move, dict):
            return 'move is not a native action object'
        if 'action' not in move:
            return 'move lacks the native action field'
        code = move.get('action')
        if code not in (0, 1):
            return 'action value is not a legal 0/1 choice'
        if isinstance(view, dict):
            rn = view.get('round_no', view.get('round', None))
            mr = view.get('max_rounds', None)
            try:
                rn_i = int(rn)
                mr_i = int(mr)
            except Exception:
                rn_i = 0
                mr_i = 0
            if mr_i > 0 and rn_i > mr_i:
                return 'current round exceeds max_rounds; no move is available'
        return None
