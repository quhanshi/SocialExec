class Rules(Program):
    def _build_states(self, board, start, pool):
        n = len(board)
        m = len(board[0]) if n else 0
        sr, sc = start[0], start[1]
        zero = (0, 0, 0, 0, 0)
        pareto = {(sr, sc): [zero]}
        stack = [(sr, sc, zero)]
        dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
        while stack:
            r, c, req = stack.pop()
            for dr, dc in dirs:
                nr = r + dr
                nc = c + dc
                if nr < 0 or nr >= n or nc < 0 or nc >= m:
                    continue
                color = board[nr][nc]
                if color < 0 or color >= 5:
                    continue
                if req[color] >= pool[color]:
                    continue
                new_list = list(req)
                new_list[color] += 1
                new = tuple(new_list)
                key = (nr, nc)
                lst = pareto.get(key)
                if lst is None:
                    pareto[key] = [new]
                    stack.append((nr, nc, new))
                    continue
                dominated = False
                for e in lst:
                    small = True
                    for i in range(5):
                        if e[i] > new[i]:
                            small = False
                            break
                    if small:
                        dominated = True
                        break
                if dominated:
                    continue
                new_lst = []
                for e in lst:
                    small = True
                    for i in range(5):
                        if new[i] > e[i]:
                            small = False
                            break
                    if not small:
                        new_lst.append(e)
                new_lst.append(new)
                pareto[key] = new_lst
                stack.append((nr, nc, new))
        states = []
        for (r, c), lst in pareto.items():
            for req in lst:
                states.append((r, c, req, sum(req)))
        return states

    def _utility(self, holdings, goal, states, start, rules):
        net_pts = rules.get('net_step_points', 100)
        goal_bonus = rules.get('goal_bonus', 500)
        unused_pts = rules.get('unused_chip_points', 50)
        d0 = abs(start[0] - goal[0]) + abs(start[1] - goal[1])
        total = sum(holdings)
        h = holdings
        best = None
        for r, c, req, length in states:
            ok = True
            for i in range(5):
                if req[i] > h[i]:
                    ok = False
                    break
            if not ok:
                continue
            dist = abs(r - goal[0]) + abs(c - goal[1])
            val = net_pts * (d0 - dist)
            if r == goal[0] and c == goal[1]:
                val += goal_bonus
            val -= unused_pts * length
            if best is None or val > best:
                best = val
        if best is None:
            best = goal_bonus if (start[0] == goal[0] and start[1] == goal[1]) else 0
        return unused_pts * total + best

    def _generate_candidates(self, pool, own_init):
        dims = [pool[i] + 1 for i in range(5)]
        prod = 1
        for d in dims:
            prod *= d
        cand = set()
        cand.add(tuple(own_init))
        cand.add(tuple(pool))
        cand.add((0, 0, 0, 0, 0))
        if prod <= 12000:
            for a in range(pool[0] + 1):
                for b in range(pool[1] + 1):
                    for c in range(pool[2] + 1):
                        for d in range(pool[3] + 1):
                            for e in range(pool[4] + 1):
                                cand.add((a, b, c, d, e))
        else:
            base = tuple(own_init)
            for i in range(5):
                for v in range(pool[i] + 1):
                    vec = list(base)
                    vec[i] = v
                    cand.add(tuple(vec))
            for i in range(5):
                for j in range(i + 1, 5):
                    if (pool[i] + 1) * (pool[j] + 1) <= 2000:
                        for vi in range(pool[i] + 1):
                            for vj in range(pool[j] + 1):
                                vec = list(base)
                                vec[i] = vi
                                vec[j] = vj
                                cand.add(tuple(vec))
                    else:
                        vals_i = set([0, pool[i], base[i], pool[i] // 2])
                        vals_j = set([0, pool[j], base[j], pool[j] // 2])
                        for vi in vals_i:
                            for vj in vals_j:
                                vec = list(base)
                                vec[i] = vi
                                vec[j] = vj
                                cand.add(tuple(vec))
            for i in range(5):
                for v in range(pool[i] + 1):
                    vec = list(pool)
                    vec[i] = v
                    cand.add(tuple(vec))
        return cand

    def propose(self, c, limit):
        view = c.view
        board = view.get('board')
        own_goal = tuple(view.get('own_goal'))
        pool = list(view.get('total_chip_pool'))
        own_init = tuple(view.get('own_initial_chips'))
        opp_init = tuple(view.get('opponent_initial_chips'))
        rules = view.get('rules', {})
        start = rules.get('start', [2, 2])
        if not isinstance(start, tuple):
            start = tuple(start)
        states = self._build_states(board, start, pool)
        own_init_util = self._utility(own_init, own_goal, states, start, rules)
        cand = self._generate_candidates(pool, own_init)
        own_map = {}
        scored = []
        for h in cand:
            if h == own_init:
                continue
            u = self._utility(h, own_goal, states, start, rules)
            own_map[h] = u
            if u > own_init_util:
                scored.append((u, h))
        scored.sort(reverse=True)
        selected = set()
        for u, h in scored[:80]:
            selected.add(h)
        buckets = {}
        for u, h in scored:
            t = sum(h)
            lst = buckets.get(t)
            if lst is None:
                lst = []
                buckets[t] = lst
            if len(lst) < 8:
                lst.append((u, h))
        for lst in buckets.values():
            for u, h in lst:
                selected.add(h)
        n = len(board)
        m = len(board[0]) if n else 0
        goals = [(r, col) for r in range(n) for col in range(m)]
        opp_init_utils = []
        for g in goals:
            opp_init_utils.append(self._utility(opp_init, g, states, start, rules))
        best_prop = None
        for h in selected:
            own_u = own_map[h]
            own_gain = own_u - own_init_util
            if own_gain <= 0:
                continue
            opp_h = tuple(pool[i] - h[i] for i in range(5))
            pos_count = 0
            for idx, g in enumerate(goals):
                u = self._utility(opp_h, g, states, start, rules)
                if u > opp_init_utils[idx]:
                    pos_count += 1
            prob = pos_count / float(len(goals)) if goals else 0.0
            expected = prob * own_gain - 2.0
            if best_prop is None or expected > best_prop[0] or (expected == best_prop[0] and own_u > best_prop[1]):
                best_prop = (expected, own_u, h, prob, own_gain)
        can_accept = bool(view.get('can_accept', False))
        incoming = view.get('incoming_offer_for_me')
        inc_util = None
        if can_accept and incoming is not None:
            inc_util = self._utility(tuple(incoming), own_goal, states, start, rules)
        baseline_net = own_init_util - 1.0
        baseline_action = {'action': 'withdraw'}
        if inc_util is not None and inc_util > own_init_util:
            baseline_net = inc_util - 1.0
            baseline_action = {'action': 'accept'}
        if best_prop is not None and best_prop[3] > 0.0:
            proposal_net = own_init_util + best_prop[0]
            h = best_prop[2]
            if proposal_net > baseline_net + 0.5:
                if can_accept and incoming is not None and tuple(h) == tuple(incoming):
                    return [{'action': 'accept'}]
                return [{'action': 'propose', 'offer': [int(x) for x in h]}]
        return [baseline_action]

    def suggest(self, c, rows):
        if rows:
            return rows[0]['action']
        return {'action': 'withdraw'}

    def fallback(self, c, rows):
        if rows:
            return rows[0]['action']
        return {'action': 'withdraw'}

    def forecast(self, c, move):
        if not isinstance(move, dict):
            return None
        a = move.get('action')
        if a != 'propose':
            return 0.0
        offer = move.get('offer')
        view = c.view
        pool = list(view.get('total_chip_pool'))
        opp_init = tuple(view.get('opponent_initial_chips'))
        board = view.get('board')
        rules = view.get('rules', {})
        start = rules.get('start', [2, 2])
        if not isinstance(start, tuple):
            start = tuple(start)
        if not isinstance(offer, list) or len(offer) != 5:
            return None
        for i, x in enumerate(offer):
            if not isinstance(x, int) or x < 0 or x > pool[i]:
                return None
        states = self._build_states(board, start, pool)
        n = len(board)
        m = len(board[0]) if n else 0
        goals = [(r, col) for r in range(n) for col in range(m)]
        if not goals:
            return 0.0
        opp_h = tuple(pool[i] - offer[i] for i in range(5))
        pos_count = 0
        for g in goals:
            init_u = self._utility(opp_init, g, states, start, rules)
            new_u = self._utility(opp_h, g, states, start, rules)
            if new_u > init_u:
                pos_count += 1
        return pos_count / float(len(goals))

    def check_candidate(self, view, move):
        if not isinstance(move, dict):
            return 'move must be an action object'
        a = move.get('action')
        if a == 'withdraw':
            return None
        if a == 'accept':
            if not view.get('can_accept', False):
                return 'accept is not legal because can_accept is false'
            return None
        if a == 'propose':
            pool = view.get('total_chip_pool')
            if pool is None:
                return 'total_chip_pool missing from view'
            offer = move.get('offer')
            if not isinstance(offer, list) or len(offer) != 5:
                return 'propose offer must be a list of 5 chip counts'
            for i, x in enumerate(offer):
                if not isinstance(x, int):
                    return 'offer[%d] is not an integer' % i
                if x < 0:
                    return 'offer[%d]=%d is negative' % (i, x)
                if x > pool[i]:
                    return 'offer[%d]=%d exceeds total_chip_pool[%d]=%d' % (i, x, i, pool[i])
            return None
        return 'unknown action %r' % (a,)
