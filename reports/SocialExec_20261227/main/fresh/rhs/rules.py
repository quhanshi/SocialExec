class Rules(Program):
    def _bit(self, v):
        if isinstance(v, dict):
            v = v.get('action')
        if v is None:
            v = None
            return None
        try:
            return int(v)
        except Exception:
            return None

    def _events(self, c):
        out = []
        h = getattr(c, 'history', None)
        if not h:
            return out
        try:
            for item in h:
                ev = None
                if isinstance(item, dict):
                    ev = item
                elif isinstance(item, (tuple, list)) and len(item) >= 3:
                    ev = item[2]
                if isinstance(ev, dict):
                    out.append(ev)
        except Exception:
            pass
        return out

    def _seq(self, view, events=None):
        opp = []
        mine = []
        rows = view.get('round_history') if isinstance(view, dict) else None
        if not rows:
            rows = events or ()
        for r in rows:
            if not isinstance(r, dict):
                continue
            o = r.get('opponent_choice', r.get('opponent', r.get('opp')))
            m = r.get('my_choice', r.get('mine', r.get('me')))
            o = self._bit(o)
            m = self._bit(m)
            if o is None or m is None:
                continue
            opp.append(o)
            mine.append(m)
        return opp, mine

    def _preds(self, opp, mine, i):
        c1 = 0
        for j in range(i):
            c1 += opp[j]
        freq = (c1 + 1.0) / (i + 2.0)
        w = 6 if i > 6 else i
        start = i - w
        c2 = 0
        for j in range(start, i):
            c2 += opp[j]
        recent = (c2 + 1.0) / (w + 2.0)
        if i >= 1:
            last = opp[i - 1]
            num = 1.0
            den = 2.0
            for j in range(1, i):
                if opp[j - 1] == last:
                    den += 1.0
                    num += opp[j]
            mk = num / den
            lastm = mine[i - 1]
            num2 = 1.0
            den2 = 2.0
            for j in range(1, i):
                if mine[j - 1] == lastm:
                    den2 += 1.0
                    num2 += opp[j]
            mkm = num2 / den2
            if lastm == 1:
                mir = 0.8
                anti = 0.2
            else:
                mir = 0.2
                anti = 0.8
        else:
            mk = 0.5
            mkm = 0.5
            mir = 0.5
            anti = 0.5
        return (freq, recent, mk, mkm, mir, anti)

    def _weights(self, opp, mine):
        n = len(opp)
        k = 6
        scores = [0.0] * k
        if n >= 2:
            for j in range(1, n):
                ps = self._preds(opp, mine, j)
                actual = opp[j]
                decay = 0.88 ** (n - 1 - j)
                for idx in range(k):
                    p = ps[idx]
                    q = p if actual == 1 else (1.0 - p)
                    if q < 0.03:
                        q = 0.03
                    elif q > 0.97:
                        q = 0.97
                    scores[idx] += decay * (q - 0.5) * 2.0
        ws = []
        for s in scores:
            if s > 4.0:
                s = 4.0
            elif s < -4.0:
                s = -4.0
            ws.append(2.0 ** s)
        return ws

    def _predict(self, view, events=None):
        if not isinstance(view, dict):
            view = {}
        opp, mine = self._seq(view, events)
        n = len(opp)
        ps = self._preds(opp, mine, n)
        ws = self._weights(opp, mine)
        tot = 0.0
        acc = 0.0
        for idx in range(len(ps)):
            w = ws[idx]
            tot += w
            acc += w * ps[idx]
        p = acc / tot if tot > 0 else 0.5
        if p < 0.02:
            p = 0.02
        elif p > 0.98:
            p = 0.98
        return p, opp, mine

    def _u(self, view, opp, mine):
        rn = None
        if isinstance(view, dict):
            rn = view.get('round_no')
            if rn is None:
                rn = view.get('round')
        if rn is None:
            rn = len(opp) + 1
        try:
            rn = int(rn)
        except Exception:
            rn = 1
        s = (rn * 2654435761 + 12345) & 0xFFFFFFFF
        for o in opp:
            s = (s * 131 + int(o) + 7) & 0xFFFFFFFF
        for m in mine:
            s = (s * 137 + int(m) + 11) & 0xFFFFFFFF
        s ^= (s << 13) & 0xFFFFFFFF
        s ^= (s >> 17)
        s ^= (s << 5) & 0xFFFFFFFF
        s &= 0xFFFFFFFF
        return s / 4294967296.0

    def _choose(self, view, events=None):
        p, opp, mine = self._predict(view, events)
        n = len(opp)
        maxr = 50
        if isinstance(view, dict):
            mr = view.get('max_rounds')
            if mr is not None:
                try:
                    maxr = int(mr)
                except Exception:
                    maxr = 50
        if maxr < 1:
            maxr = 1
        prog = n / float(maxr)
        if prog > 1.0:
            prog = 1.0
        role = ''
        if isinstance(view, dict):
            role = view.get('role') or view.get('seat') or ''
        role = str(role).lower()
        hider = ('hid' in role) or ('seek' not in role)
        conf = abs(p - 0.5) * 2.0
        risk = 0.0
        if n >= 4:
            w = 6 if n >= 6 else n
            matched = 0
            for j in range(n - w, n):
                if opp[j] == mine[j]:
                    matched += 1
            mrate = matched / float(w)
            if hider:
                bad = mrate - 0.5
            else:
                bad = 0.5 - mrate
            if bad > 0:
                risk = bad * 2.0
        if n >= 6:
            w2 = 8 if n >= 8 else n
            cnt = 0
            for j in range(n - w2, n):
                cnt += mine[j]
            skew = abs(cnt / float(w2) - 0.5) * 2.0
            if skew > 0.6:
                r2 = (skew - 0.6) / 0.4 * 0.8
                if r2 > risk:
                    risk = r2
        if risk > 1.0:
            risk = 1.0
        conf_eff = conf * (1.0 - 0.7 * risk)
        intensity = 0.4 + 0.5 * conf_eff * (0.5 + 0.5 * prog)
        if hider:
            ideal = 0.5 - (p - 0.5) * intensity
        else:
            ideal = 0.5 + (p - 0.5) * intensity
        eps = 0.06 + 0.30 * risk + 0.10 * (1.0 - conf_eff)
        if eps > 0.6:
            eps = 0.6
        fp = (1.0 - eps) * ideal + eps * 0.5
        if fp < 0.0:
            fp = 0.0
        elif fp > 1.0:
            fp = 1.0
        if conf_eff >= 0.55:
            return 1 if fp >= 0.5 else 0
        u = self._u(view, opp, mine)
        return 1 if u < fp else 0

    def suggest(self, c, rows):
        view = getattr(c, 'view', None)
        if not isinstance(view, dict):
            view = {}
        events = self._events(c)
        chosen = self._choose(view, events)
        for row in rows:
            if isinstance(row, dict):
                act = row.get('action')
                if self._bit(act) == chosen:
                    return act
        for row in rows:
            if isinstance(row, dict):
                return row.get('action')
        return None

    def fallback(self, c, rows):
        view = getattr(c, 'view', None)
        if not isinstance(view, dict):
            view = {}
        events = self._events(c)
        chosen = self._choose(view, events)
        for row in rows:
            if isinstance(row, dict):
                act = row.get('action')
                if self._bit(act) == chosen:
                    return act
        for row in rows:
            if isinstance(row, dict):
                return row.get('action')
        return None

    def forecast(self, c, move):
        view = getattr(c, 'view', None)
        if not isinstance(view, dict):
            view = {}
        events = self._events(c)
        p, opp, mine = self._predict(view, events)
        b = self._bit(move)
        if b is not None and len(opp) >= 6:
            last = mine[-1]
            lag_same = 0
            for j in range(1, len(opp)):
                if mine[j - 1] == opp[j]:
                    lag_same += 1
            tot = len(opp) - 1
            corr = lag_same / float(tot) - 0.5
            shift = corr * 0.05
            if b != last:
                shift = -shift
            p = p + shift
        if p < 0.0:
            p = 0.0
        elif p > 1.0:
            p = 1.0
        return p

    def check_candidate(self, view, move):
        if not isinstance(move, dict):
            return '动作必须是包含 action 字段的对象'
        if 'action' not in move:
            return '动作缺少 action 字段'
        inner = move.get('action')
        if isinstance(inner, dict):
            if 'action' not in inner:
                return '嵌套动作缺少 action 字段'
            inner = inner.get('action')
        ok = False
        if inner in (0, 1):
            ok = True
        elif isinstance(inner, str) and inner.strip() in ('0', '1'):
            ok = True
        if not ok:
            return 'action 必须为 0 或 1'
        if isinstance(view, dict):
            mr = view.get('max_rounds')
            rn = view.get('round_no')
            if rn is None:
                rn = view.get('round')
            if mr is not None and rn is not None:
                try:
                    if int(rn) > int(mr):
                        return '对局已超过最大轮数，不能继续行动'
                except Exception:
                    pass
        return None

    def review(self, view, move):
        return False
