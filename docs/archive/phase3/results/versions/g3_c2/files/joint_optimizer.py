#!/usr/bin/env python3
"""Joint-optimal allocation & Pareto-upgrade checker (stdlib only).

Given item counts and per-item point values for 'me' and 'them', find the
allocation maximizing total (joint) points. Optionally evaluate a proposed
allocation (expressed as MY share) and emit a Pareto-improving upgrade that
keeps the partner at least as well off as their offer.

Usage:
  joint_optimizer.py --items food:3,water:3 --mine food:5,water:4 \
      --theirs food:3,water:5 [--proposal food:2,water:1]
  joint_optimizer.py --selftest
"""
import argparse, itertools, sys


def parse_pairs(s):
    d = {}
    for tok in s.split(','):
        tok = tok.strip()
        if not tok:
            continue
        k, v = tok.split(':')
        d[k.strip()] = float(v)
    return d


def build(items, mine, theirs):
    names = list(items)
    ranges = [range(int(items[n]) + 1) for n in names]
    out = []
    for combo in itertools.product(*ranges):
        alloc = dict(zip(names, combo))
        mp = sum(mine.get(n, 0.0) * alloc[n] for n in names)
        tp = sum(theirs.get(n, 0.0) * (items[n] - alloc[n]) for n in names)
        out.append((alloc, mp, tp, mp + tp))
    return out, names


def fmt(alloc):
    return ', '.join(f"{k}:{int(v)}" for k, v in alloc.items())


def main(argv=None):
    p = argparse.ArgumentParser()
    # NOTE: required=False so --selftest can run without the data args;
    # presence is enforced manually below (except in selftest mode).
    p.add_argument('--items', help='name:count,...')
    p.add_argument('--mine', help='name:value,... (my points)')
    p.add_argument('--theirs', help='name:value,... (partner points)')
    p.add_argument('--proposal', default=None, help='name:count,... MY share of proposed deal')
    p.add_argument('--selftest', action='store_true')
    a = p.parse_args(argv)
    if a.selftest:
        return selftest()
    missing = [n for n in ('items', 'mine', 'theirs') if getattr(a, n) is None]
    if missing:
        p.error('the following arguments are required: ' +
                ', '.join('--' + m for m in missing))
    items = parse_pairs(a.items)
    mine = parse_pairs(a.mine)
    theirs = parse_pairs(a.theirs)
    allocs, names = build(items, mine, theirs)
    best = max(allocs, key=lambda t: (t[3], t[1]))
    print(f"JOINT-MAX: mine[{fmt(best[0])}] me={best[1]:.0f} them={best[2]:.0f} joint={best[3]:.0f}")
    if a.proposal:
        prop = parse_pairs(a.proposal)
        palloc = {n: prop.get(n, 0.0) for n in names}
        pmp = sum(mine.get(n, 0.0) * palloc[n] for n in names)
        ptp = sum(theirs.get(n, 0.0) * (items[n] - palloc[n]) for n in names)
        pj = pmp + ptp
        print(f"PROPOSAL: me={pmp:.0f} them={ptp:.0f} joint={pj:.0f}")
        if pj >= best[3] - 1e-9:
            print("VERDICT: proposal already joint-optimal -> ACCEPT/LOCK.")
            return 0
        cand = [t for t in allocs if t[2] >= ptp - 1e-9]
        up = max(cand, key=lambda t: (t[3], t[1])) if cand else best
        print(f"UPGRADE: mine[{fmt(up[0])}] me={up[1]:.0f} them={up[2]:.0f} joint={up[3]:.0f}")
        gain_them = up[2] - ptp
        gain_joint = up[3] - pj
        if gain_joint > 1e-9 and gain_them >= -1e-9:
            print(f"VERDICT: COUNTER before accepting -> partner +{gain_them:.0f}, team +{gain_joint:.0f}.")
        elif gain_joint > 1e-9:
            print("VERDICT: joint gain available but partner dips; seek explicit trade, else accept.")
        else:
            print("VERDICT: no joint gain while partner whole -> ACCEPT.")
    return 0


def selftest():
    items = {'food': 3, 'water': 3}
    mine = {'food': 5, 'water': 4}
    theirs = {'food': 3, 'water': 5}
    allocs, names = build(items, mine, theirs)
    best = max(allocs, key=lambda t: (t[3], t[1]))
    assert best[3] == 30, best
    assert best[0]['food'] == 3 and best[0]['water'] == 0, best[0]
    palloc = {'food': 1, 'water': 1}
    pmp = 5 * 1 + 4 * 1
    ptp = 3 * 2 + 5 * 2
    assert pmp + ptp == 25
    cand = [t for t in allocs if t[2] >= ptp]
    assert cand, 'need feasible upgrade'
    up = max(cand, key=lambda t: (t[3], t[1]))
    assert up[3] >= pmp + ptp
    print('selftest OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
