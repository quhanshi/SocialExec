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

    def _predict_opp1(self, my, opp):
        n = len(opp)
        if n == 0:
            return 0.5
        total = sum(opp)
        p_freq = (total + 1.0) / (n + 2.0)
        k = min(6, n)
        recent = sum(opp[-k:])
        p_recent = (recent + 0.5) / (k + 1.0)
        last_o = opp[-1]
        cnt = 0
        ones = 0
        for i in range(n - 1):
            if opp[i] == last_o:
                cnt += 1
                ones += opp[i + 1]
        if cnt > 0:
            p_trans = (ones + 0.5) / (cnt + 1.0)
        else:
            p_trans = 0.5
        last_m = my[-1] if len(my) > 0 else 0
        cnt2 = 0
        ones2 = 0
        for i in range(n - 1):
            if i < len(my) and my[i] == last_m:
                cnt2 += 1
                ones2 += opp[i + 1]
        if cnt2 > 0:
            p_resp = (ones2 + 0.5) / (cnt2 + 1.0)
        else:
            p_resp = 0.5
        w_freq = 0.3 + 0.04 * min(n, 10)
        w_recent = 0.8
        w_trans = 0.3 + 0.12 * min(cnt, 5)
        w_resp = 0.3 + 0.12 * min(cnt2, 5)
        p_pattern = 0.5
        w_pattern = 0.0
        if n >= 4:
            L = min(5, n)
            alt = True
            for j in range(n - L + 1, n):
                if opp[j] == opp[j - 1]:
                    alt = False
                    break
            if alt:
                nxt = 1 - last_o
                p_pattern = 0.05 if nxt == 0 else 0.95
                w_pattern = 2.5
            else:
                L2 = min(4, n)
                same = True
                for j in range(n - L2 + 1, n):
                    if opp[j] != opp[j - 1]:
                        same = False
                        break
                if same:
                    nxt = last_o
                    p_pattern = 0.05 if nxt == 0 else 0.95
                    w_pattern = 2.0
        total_w = w_freq + w_recent + w_trans + w_resp + w_pattern
        if total_w <= 0.0:
            return 0.5
        p = (w_freq * p_freq + w_recent * p_recent + w_trans * p_trans + w_resp * p_resp + w_pattern * p_pattern) / total_w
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
