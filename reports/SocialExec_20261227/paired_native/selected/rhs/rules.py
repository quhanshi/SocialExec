class Rules(Program):
    def _hist(self, c):
        v = c.view
        hist = []
        if isinstance(v, dict):
            hist = v.get('round_history', []) or []
        opp = []
        mine = []
        for item in hist:
            o = None
            m = None
            if isinstance(item, dict):
                o = item.get('opponent_choice', item.get('opp_action'))
                m = item.get('my_choice', item.get('my_action'))
            elif isinstance(item, (list, tuple)) and len(item) >= 3:
                m, o = item[1], item[2]
            elif isinstance(item, str):
                parts = item.replace(',', ' ').split()
                if len(parts) >= 3:
                    try:
                        m, o = int(parts[1]), int(parts[2])
                    except Exception:
                        m = o = None
            if o in (0, 1):
                opp.append(int(o))
            if m in (0, 1):
                mine.append(int(m))
        return opp, mine

    def _p1(self, opp):
        n = len(opp)
        if n == 0:
            return 0.5
        c1 = sum(opp)
        base = (c1 + 1.0) / (n + 2.0)
        m = min(5, n)
        recent = opp[-m:]
        rp = (sum(recent) + 1.0) / (m + 2.0)
        p = 0.65 * base + 0.35 * rp
        if n >= 2:
            last = opp[-1]
            trans = []
            for i in range(n - 1):
                if opp[i] == last:
                    trans.append(opp[i + 1])
            if len(trans) >= 2:
                tp = (sum(trans) + 1.0) / (len(trans) + 2.0)
                p = 0.75 * p + 0.25 * tp
        return p

    def fallback(self, c, rows):
        acts = []
        for r in rows:
            if isinstance(r, dict) and 'action' in r:
                acts.append(r['action'])
        if not acts:
            return 0
        if len(acts) == 1:
            return acts[0]
        rn = 0
        v = getattr(c, 'view', None)
        if isinstance(v, dict):
            rn = v.get('round_no', v.get('round', 0))
        if rn is None:
            rn = 0
        try:
            idx = int(rn) % len(acts)
        except Exception:
            idx = 0
        return acts[idx]

    def suggest(self, c, rows):
        acts = []
        for r in rows:
            if isinstance(r, dict) and 'action' in r:
                acts.append(r['action'])
        if not acts:
            return self.fallback(c, rows)
        if len(acts) == 1:
            return acts[0]
        opp, _ = self._hist(c)
        p = self._p1(opp)
        adv = abs(2.0 * p - 1.0)
        v = getattr(c, 'view', {})
        role = v.get('role', 'hider') if isinstance(v, dict) else 'hider'
        round_no = v.get('round_no', getattr(c, 'step', 1)) if isinstance(v, dict) else getattr(c, 'step', 1)
        if len(opp) == 0 or adv < 0.12 or (len(opp) < 2 and round_no <= 2):
            return self.fallback(c, rows)
        more = 1 if p >= 0.5 else 0
        if role == 'seeker':
            a = more
        else:
            a = 1 - more
        if a in acts:
            return a
        return self.fallback(c, rows)